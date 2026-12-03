"""ClassroomCast supervisor: owns the whole live pipeline.

One asyncio loop, one second per tick. It starts MediaMTX, watches which
sources are actually ready, runs or stops the FFmpeg compositor, tracks TV
viewers, applies adaptive profiles and notices LAN address changes.

Nothing here transcodes video. FFmpeg is the only process that touches frames.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from .certs import CertInfo, ensure_certs
from .compositor import Compositor, Sources
from .config import PROFILE_ORDER, Config, Profile, profile_choices
from .db import Database
from .logs import setup_logging
from .mediamtx import MediaMTX, ensure_publish_password
from .security import AuthManager, PinStore, SecretStore
from .util import (
    iso_now,
    lan_addresses,
    lan_cidr,
    primary_lan_ip,
    tail_file,
    wifi_info,
)

VIEWER_TTL_SECONDS = 15.0
AUDIO_CODECS = {"opus", "mpeg-4 audio", "aac", "mp3", "ac-3", "e-ac-3"}

STATE_IDLE = "idle"
STATE_LIVE = "live"


@dataclass
class Viewer:
    id: str
    ip: str
    mode: str = "webrtc"
    first_seen: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)
    rtt_ms: float | None = None
    bitrate_kbps: float | None = None
    loss_pct: float | None = None
    jitter_ms: float | None = None
    stalls: int | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    latency_ms: float | None = None
    user_agent: str = ""

    def update(self, payload: dict[str, Any]) -> None:
        self.last_seen = time.monotonic()
        self.mode = payload.get("mode", self.mode)
        for key in (
            "rtt_ms",
            "bitrate_kbps",
            "loss_pct",
            "jitter_ms",
            "stalls",
            "width",
            "height",
            "fps",
            "latency_ms",
        ):
            if key in payload and payload[key] is not None:
                setattr(self, key, payload[key])
        if payload.get("user_agent"):
            self.user_agent = str(payload["user_agent"])[:400]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ip": self.ip,
            "mode": self.mode,
            "connected_seconds": round(time.monotonic() - self.first_seen, 1),
            "last_seen_seconds": round(time.monotonic() - self.last_seen, 1),
            "rtt_ms": self.rtt_ms,
            "bitrate_kbps": self.bitrate_kbps,
            "loss_pct": self.loss_pct,
            "jitter_ms": self.jitter_ms,
            "stalls": self.stalls,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "latency_ms": self.latency_ms,
            "user_agent": self.user_agent,
        }


class Supervisor:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        cfg.ensure_dirs()
        self.log = setup_logging(cfg.paths.logs)
        self.db = Database(cfg.paths.db)
        self.pins = PinStore(cfg.paths.pin_file)
        self.viewer_pins = PinStore(cfg.paths.var / "viewer_pin.txt")
        self.secret = SecretStore(cfg.paths.secret_file)
        self.auth = AuthManager(
            self.secret.secret,
            self.pins,
            ttl_hours=cfg.server.auth_ttl_hours,
            viewer_pins=self.viewer_pins,
        )
        self.publish_password = ensure_publish_password(cfg)
        self._initial_camera = str(
            self.db.get_setting("camera_source", cfg.camera.source) or ""
        )
        self.mediamtx = MediaMTX(
            cfg, publish_password=self.publish_password, camera_source=self._initial_camera
        )
        self.compositor = Compositor(cfg)

        self.state = STATE_IDLE
        self.session_id: str | None = None
        self.session_started_at: float | None = None
        self.preferred_profile = str(self.db.get_setting("profile", cfg.stream.profile))
        if self.preferred_profile not in cfg.profiles:
            self.preferred_profile = cfg.stream.profile
        self.effective_profile = self.preferred_profile
        self.auto_quality = bool(self.db.get_setting("auto_quality", cfg.stream.auto_quality))
        self.composition = str(self.db.get_setting("composition", cfg.stream.composition))
        if self.composition not in {"pip", "screen", "camera"}:
            self.composition = cfg.stream.composition
        self.audio_source = str(self.db.get_setting("audio_source", cfg.stream.audio_source))
        if self.audio_source not in {"auto", "camera", "screen", "mix", "silent"}:
            self.audio_source = cfg.stream.audio_source
        self.engine = str(self.db.get_setting("engine", cfg.stream.engine))
        if self.engine not in {"ffmpeg", "obs"}:
            self.engine = "ffmpeg"
        self.viewer_requires_pin = bool(
            self.db.get_setting("viewer_requires_pin", cfg.server.viewer_requires_pin)
        )
        self.compositor.set_options(
            audio_source=self.audio_source, composition=self.composition
        )

        self.viewers: dict[str, Viewer] = {}
        self.events: deque[dict[str, Any]] = deque(maxlen=200)
        self.cert_info: CertInfo | None = None
        self.lan_ip = primary_lan_ip()

        self._encoder: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._tick = 0
        self._paths: dict[str, dict[str, Any]] = {}
        self._started_at = time.monotonic()
        self._last_network_check = 0.0
        self._last_mediamtx_attempt = 0.0
        self._mediamtx_backoff = 0.0
        self._no_source_since: float | None = None
        self._last_quality_switch = 0.0
        self._bad_since: float | None = None
        self._good_since: float | None = None
        self._cpu_readings: deque[float] = deque(maxlen=8)
        self._cpu = 0.0
        self._mem_percent = 0.0
        self._disk_free_gb = 0.0
        self._last_error: dict[str, Any] | None = None
        self._last_live_bytes: int | None = None
        self._last_live_at = 0.0
        self._live_kbps = 0.0
        self._proc_cache: dict[int, Any] = {}
        psutil.cpu_percent(interval=None)


    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        self.cfg.ensure_dirs()
        await self._refresh_network(force=True)
        await self._ensure_mediamtx(force=True)
        self._encoder = self._choose_encoder()
        self.log.info("controller ready (encoder=%s, ip=%s)", self._encoder, self.lan_ip)
        self._task = asyncio.create_task(self._loop(), name="classroomcast-supervisor")

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.state == STATE_LIVE:
            self.state = STATE_IDLE
            if self.session_id:
                self.db.end_session(self.session_id, "controller shutdown")
        await self.compositor.stop("controller shutdown")
        await self.mediamtx.stop()
        await self.mediamtx.close()
        self.db.add_event("info", "controller", "Controller stopped")
        self.db.close()

    async def _loop(self) -> None:
        while not self._stopping:
            started = time.monotonic()
            try:
                await self._step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # keep the classroom running
                self.log.exception("supervisor tick failed: %s", exc)
                self._event("error", "supervisor", f"Supervisor error: {exc}")
            delay = max(0.2, 1.0 - (time.monotonic() - started))
            await asyncio.sleep(delay)

    async def _step(self) -> None:
        self._tick += 1
        if self._tick % 3 == 0:
            self._sample_system()
        if time.monotonic() - self._last_network_check >= 10:
            await self._refresh_network()
            self._last_network_check = time.monotonic()

        await self._ensure_mediamtx()
        self._paths = await self.mediamtx.paths()
        self._sample_live_rate()

        if self.state == STATE_LIVE:
            await self._apply_pipeline()
            self._expire_viewers()
            self._maybe_auto_quality()
            self._maybe_auto_stop()
        else:
            if self.compositor.running:
                await self.compositor.stop("session idle")
            self._expire_viewers()

        if self._tick % 30 == 0:
            await self._record_health()

    # ---------------------------------------------------------------- helpers
    def _event(self, level: str, source: str, message: str, **data: Any) -> None:
        entry = {
            "ts": iso_now(),
            "level": level,
            "source": source,
            "message": message,
            "data": data or None,
        }
        self.events.append(entry)
        self.db.add_event(level, source, message, data or None)
        if level in {"error", "warning"}:
            self._last_error = entry

    async def _record_health(self) -> None:
        data = {
            "cpu": round(self._cpu, 1),
            "mem": round(self._mem_percent, 1),
            "live": self.compositor.running,
            "viewers": len(self.viewers),
        }
        self.db.add_event("debug", "health", "periodic health sample", data)

    def _sample_system(self) -> None:
        try:
            self._cpu = psutil.cpu_percent(interval=None)
            self._cpu_readings.append(self._cpu)
            self._mem_percent = psutil.virtual_memory().percent
            self._disk_free_gb = psutil.disk_usage(str(self.cfg.paths.var)).free / (1024**3)
        except OSError:
            pass

    def _choose_encoder(self) -> str:
        wanted = self.cfg.stream.encoder
        if wanted in {"x264", "vaapi"}:
            return wanted
        # Auto prefers x264: the VA-API driver on 6th-8th gen Intel only exposes
        # CQP, which ignores -maxrate, so a busy screen can exceed the profile's
        # Wi-Fi budget. x264 honours maxrate/bufsize and still encodes 720p30
        # faster than realtime here. VA-API remains an explicit low-CPU choice.
        return "x264"

    async def _ensure_mediamtx(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_mediamtx_attempt < self._mediamtx_backoff:
            return
        self._last_mediamtx_attempt = now
        ok = await self.mediamtx.ensure_started(self.lan_ip)
        if ok:
            self._mediamtx_backoff = 0.0
            self.mediamtx.camera_source = self.camera_source
            return
        self._mediamtx_backoff = min(15.0, max(2.0, self._mediamtx_backoff * 2))
        self._event(
            "error",
            "mediamtx",
            f"MediaMTX is not available: {self.mediamtx.last_error or 'unknown error'}",
        )

    async def _refresh_network(self, force: bool = False) -> None:
        ip = primary_lan_ip()
        changed = ip != self.lan_ip
        if changed or force or self.cert_info is None:
            old = self.lan_ip
            self.lan_ip = ip
            try:
                self.cert_info = ensure_certs(
                    self.cfg.paths.certs,
                    ips=sorted({ip, "127.0.0.1"}),
                    hostnames=[self.cfg.server.hostname, "localhost"],
                )
            except Exception as exc:
                self._event("error", "certs", f"Certificate setup failed: {exc}")
            if changed and not force:
                self._event(
                    "warning",
                    "network",
                    f"LAN address changed from {old} to {ip}",
                    old=old,
                    new=ip,
                )
                await self.mediamtx.restart(self.lan_ip)
                if self.state == STATE_LIVE:
                    await self.compositor.stop("LAN address changed")

    # ---------------------------------------------------------------- sources
    @property
    def camera_source(self) -> str:
        return str(self.db.get_setting("camera_source", self.cfg.camera.source) or "")

    def _path(self, name: str) -> dict[str, Any]:
        return self._paths.get(name, {})

    def _has_audio(self, name: str) -> bool:
        tracks = self._path(name).get("tracks") or []
        return any(str(t).lower() in AUDIO_CODECS for t in tracks)

    def _sample_live_rate(self) -> None:
        """Measure the program bitrate from MediaMTX byte counters.

        FFmpeg's own ``bitrate=`` progress value is N/A for the RTSP muxer on
        this build, so byte deltas are the honest number shown in the UI.
        """
        live = self._path(self.cfg.mediamtx.live_path)
        if not live.get("ready"):
            self._last_live_bytes = None
            self._live_kbps = 0.0
            return
        total = int(live.get("bytes_received") or 0)
        now = time.monotonic()
        if self._last_live_bytes is not None and now - self._last_live_at >= 0.8:
            delta = total - self._last_live_bytes
            if delta >= 0:
                self._live_kbps = delta * 8 / 1000 / (now - self._last_live_at)
        self._last_live_bytes = total
        self._last_live_at = now

    def source_state(self) -> dict[str, Any]:
        screen = self._path(self.cfg.mediamtx.screen_path)
        cam = self._path(self.cfg.mediamtx.camera_path)
        live = self._path(self.cfg.mediamtx.live_path)
        hls = self._path(self.cfg.mediamtx.hls_path)
        return {
            "screen": {
                "ready": bool(screen.get("ready")),
                "readers": int(screen.get("readers", 0) or 0),
                "audio": self._has_audio(self.cfg.mediamtx.screen_path),
                "tracks": screen.get("tracks", []),
            },
            "camera": {
                "ready": bool(cam.get("ready")),
                "readers": int(cam.get("readers", 0) or 0),
                "audio": self._has_audio(self.cfg.mediamtx.camera_path),
                "tracks": cam.get("tracks", []),
            },
            "live": {
                "ready": bool(live.get("ready")),
                "readers": int(live.get("readers", 0) or 0),
                "tracks": live.get("tracks", []),
                "bytes_received": live.get("bytes_received", 0),
                "bytes_sent": live.get("bytes_sent", 0),
                "bitrate_kbps": round(self._live_kbps, 1),
            },
            "hls": {
                "ready": bool(hls.get("ready")),
                "readers": int(hls.get("readers", 0) or 0),
                "tracks": hls.get("tracks", []),
            },
        }

    def desired_sources(self) -> Sources:
        src = self.source_state()
        screen_ready = src["screen"]["ready"]
        camera_ready = src["camera"]["ready"]
        mode = self.composition
        use_screen = screen_ready
        use_camera = camera_ready
        if mode == "screen":
            use_camera = False
            if not screen_ready:
                use_camera, use_screen = camera_ready, False
        elif mode == "camera":
            use_screen = False
            if not camera_ready:
                use_screen, use_camera = screen_ready, False
        if mode == "pip":
            use_screen, use_camera = screen_ready, camera_ready
        return Sources(
            screen=use_screen,
            camera=use_camera,
            screen_audio=bool(src["screen"]["audio"]),
            camera_audio=bool(src["camera"]["audio"]),
        )

    async def _apply_pipeline(self) -> None:
        sources = self.desired_sources()
        if not sources.any_video:
            self._no_source_since = self._no_source_since or time.monotonic()
            if self.compositor.running:
                await self.compositor.stop("no video source")
            self._last_error = {
                "ts": iso_now(),
                "level": "warning",
                "source": "sources",
                "message": "Waiting for a screen share or the phone camera",
            }
            return
        self._no_source_since = None
        self.compositor.set_options(
            audio_source=self.audio_source, composition=self.composition
        )
        profile = self.cfg.profiles[self.effective_profile]
        encoder = self._encoder or self._choose_encoder()
        ok = await self.compositor.ensure(sources, profile, encoder)
        if not ok and self.compositor.stats.last_error:
            self._event("error", "compositor", self.compositor.stats.last_error)

    # ---------------------------------------------------------------- session
    async def start_session(self) -> dict[str, Any]:
        if self.state == STATE_LIVE:
            return {"ok": True, "state": self.state, "session_id": self.session_id}
        self.state = STATE_LIVE
        self.session_id = secrets.token_hex(8)
        self.session_started_at = time.monotonic()
        self.db.start_session(self.session_id, self.effective_profile)
        self._event("info", "session", "Class session started", session_id=self.session_id)
        return {"ok": True, "state": self.state, "session_id": self.session_id}

    async def stop_session(self, reason: str = "teacher stopped") -> dict[str, Any]:
        if self.state != STATE_LIVE:
            return {"ok": True, "state": self.state}
        self.state = STATE_IDLE
        if self.session_id:
            self.db.end_session(self.session_id, reason)
        self.session_id = None
        self.session_started_at = None
        await self.compositor.stop(reason)
        self._bad_since = None
        self._good_since = None
        self._event("info", "session", f"Class session stopped ({reason})")
        return {"ok": True, "state": self.state}

    def _maybe_auto_stop(self) -> None:
        minutes = self.cfg.server.session_auto_stop_minutes
        if not minutes or not self.session_started_at:
            return
        idle_viewers = not self.viewers
        sources = self.source_state()
        no_sources = not sources["screen"]["ready"] and not sources["camera"]["ready"]
        if idle_viewers and no_sources:
            if time.monotonic() - self.session_started_at > minutes * 60:
                asyncio.create_task(self.stop_session("auto-stop: no viewers or sources"))

    # ---------------------------------------------------------------- viewers
    def touch_viewer(self, payload: dict[str, Any], ip: str) -> dict[str, Any]:
        viewer_id = str(payload.get("id") or "").strip()
        if not viewer_id:
            return {"ok": False, "error": "viewer id required"}
        viewer = self.viewers.get(viewer_id)
        if viewer is None:
            viewer = Viewer(id=viewer_id, ip=ip)
            self.viewers[viewer_id] = viewer
            self._event("info", "viewer", f"Viewer connected from {ip}", viewer=viewer_id)
        viewer.update(payload)
        return {"ok": True, "viewers": len(self.viewers)}

    def viewer_event(self, payload: dict[str, Any]) -> None:
        viewer_id = str(payload.get("id") or "")
        event = str(payload.get("event") or "event")
        detail = payload.get("detail") or {}
        viewer = self.viewers.get(viewer_id)
        if viewer:
            viewer.last_seen = time.monotonic()
        self._event(
            "info",
            "viewer",
            f"Viewer {viewer_id or '?'} reported {event}",
            viewer=viewer_id,
            detail=detail,
        )

    def _expire_viewers(self) -> None:
        now = time.monotonic()
        for viewer_id, viewer in list(self.viewers.items()):
            if now - viewer.last_seen > VIEWER_TTL_SECONDS:
                self.viewers.pop(viewer_id, None)
                self._event("info", "viewer", "Viewer disconnected (heartbeat timeout)", viewer=viewer_id)

    # ---------------------------------------------------------------- quality
    def set_profile(self, name: str) -> dict[str, Any]:
        if name not in self.cfg.profiles:
            raise ValueError(f"unknown profile: {name}")
        self.preferred_profile = name
        self.effective_profile = name
        self.db.set_setting("profile", name)
        self._bad_since = None
        self._good_since = None
        self._event("info", "quality", f"Preferred profile set to {name}")
        return {"ok": True, "profile": name}

    def set_auto_quality(self, enabled: bool) -> dict[str, Any]:
        self.auto_quality = bool(enabled)
        self.db.set_setting("auto_quality", self.auto_quality)
        if not self.auto_quality:
            self.effective_profile = self.preferred_profile
        self._event("info", "quality", f"Adaptive quality {'enabled' if enabled else 'disabled'}")
        return {"ok": True, "auto_quality": self.auto_quality}

    def _viewer_signals(self) -> tuple[float | None, float | None, int]:
        losses = [v.loss_pct for v in self.viewers.values() if v.loss_pct is not None]
        rtts = [v.rtt_ms for v in self.viewers.values() if v.rtt_ms is not None]
        stalls = sum(v.stalls or 0 for v in self.viewers.values())
        avg_loss = sum(losses) / len(losses) if losses else None
        avg_rtt = sum(rtts) / len(rtts) if rtts else None
        return avg_loss, avg_rtt, stalls

    def _maybe_auto_quality(self) -> None:
        if not self.auto_quality:
            return
        now = time.monotonic()
        index = PROFILE_ORDER.index(self.effective_profile) if self.effective_profile in PROFILE_ORDER else 1
        preferred_index = (
            PROFILE_ORDER.index(self.preferred_profile) if self.preferred_profile in PROFILE_ORDER else 1
        )
        avg_loss, avg_rtt, _stalls = self._viewer_signals()
        cpu = self._cpu
        bad = (
            (avg_loss is not None and avg_loss >= 3.0)
            or (avg_rtt is not None and avg_rtt >= 700)
            or cpu >= 92
        )
        good = (
            avg_loss is not None
            and avg_loss < 1.0
            and (avg_rtt is None or avg_rtt < 250)
            and cpu < 60
        )
        if bad and index > 0:
            self._good_since = None
            self._bad_since = self._bad_since or now
            if now - self._bad_since >= 8 and now - self._last_quality_switch >= 22:
                self._switch_profile(PROFILE_ORDER[index - 1], "network or CPU pressure")
        elif good and index < preferred_index:
            self._bad_since = None
            self._good_since = self._good_since or now
            if now - self._good_since >= 40 and now - self._last_quality_switch >= 22:
                self._switch_profile(PROFILE_ORDER[index + 1], "conditions recovered")
        else:
            if not bad:
                self._bad_since = None
            if not good:
                self._good_since = None

    def _switch_profile(self, name: str, reason: str) -> None:
        if name == self.effective_profile:
            return
        old = self.effective_profile
        self.effective_profile = name
        self._last_quality_switch = time.monotonic()
        self._bad_since = None
        self._good_since = None
        self._event(
            "warning" if PROFILE_ORDER.index(name) < PROFILE_ORDER.index(old) else "info",
            "quality",
            f"Adaptive quality switched {old} -> {name} ({reason})",
            **{"from": old, "to": name, "reason": reason},
        )

    # ---------------------------------------------------------------- settings
    def set_camera_source(self, source: str) -> dict[str, Any]:
        source = (source or "").strip()
        self.db.set_setting("camera_source", source)
        self.mediamtx.camera_source = source
        self._event(
            "info",
            "camera",
            "Camera pull source updated" if source else "Camera set to push mode",
            source=source or None,
        )
        return {"ok": True, "camera_source": source}

    def set_composition(self, mode: str) -> dict[str, Any]:
        if mode not in {"pip", "screen", "camera"}:
            raise ValueError("composition must be pip, screen or camera")
        self.composition = mode
        self.db.set_setting("composition", mode)
        self._event("info", "composition", f"Composition set to {mode}")
        return {"ok": True, "composition": mode}

    def set_audio_source(self, mode: str) -> dict[str, Any]:
        if mode not in {"auto", "camera", "screen", "mix", "silent"}:
            raise ValueError("unknown audio source")
        self.audio_source = mode
        self.db.set_setting("audio_source", mode)
        self._event("info", "audio", f"Audio source set to {mode}")
        return {"ok": True, "audio_source": mode}

    def set_engine(self, engine: str) -> dict[str, Any]:
        if engine not in {"ffmpeg", "obs"}:
            raise ValueError("engine must be ffmpeg or obs")
        self.engine = engine
        self.db.set_setting("engine", engine)
        self._event("info", "engine", f"Compositor engine set to {engine}")
        return {"ok": True, "engine": engine, "note": "OBS is optional and not started automatically"}

    def set_viewer_pin(self, enabled: bool) -> dict[str, Any]:
        self.viewer_requires_pin = bool(enabled)
        self.db.set_setting("viewer_requires_pin", self.viewer_requires_pin)
        self._event("info", "security", f"Viewer PIN {'required' if enabled else 'not required'}")
        return {"ok": True, "viewer_requires_pin": self.viewer_requires_pin}

    async def restart_pipeline(self) -> dict[str, Any]:
        await self.compositor.stop("manual restart")
        if self.state == STATE_LIVE:
            await self._apply_pipeline()
        self._event("info", "compositor", "Pipeline restart requested")
        return {"ok": True}

    async def regenerate_certs(self) -> dict[str, Any]:
        self.cert_info = ensure_certs(
            self.cfg.paths.certs,
            ips=sorted({self.lan_ip, "127.0.0.1"}),
            hostnames=[self.cfg.server.hostname, "localhost"],
            force=True,
        )
        self._event("warning", "certs", "TLS certificates regenerated; re-trust the CA")
        return {"ok": True, "ca_fingerprint": self.cert_info.ca_fingerprint}

    def rotate_pin(self) -> dict[str, Any]:
        pin = self.pins.rotate()
        self._event("warning", "security", "Session PIN rotated")
        return {"ok": True, "pin": pin}

    def rotate_viewer_pin(self) -> dict[str, Any]:
        pin = self.viewer_pins.rotate()
        self._event("warning", "security", "Viewer PIN rotated")
        return {"ok": True, "pin": pin}

    # ---------------------------------------------------------------- camera
    def camera_credentials(self) -> dict[str, Any]:
        host = self.lan_ip
        user = self.cfg.camera.publish_user
        password = self.publish_password
        path = self.cfg.mediamtx.camera_path
        return {
            "mode": "pull" if self.camera_source else "push",
            "source": self.camera_source,
            "rtsp_url": f"rtsp://{user}:{password}@{host}:{self.cfg.mediamtx.rtsp_port}/{path}",
            "rtmp_url": f"rtmp://{user}:{password}@{host}:{self.cfg.mediamtx.rtmp_port}/{path}",
            "srt_url": (
                f"srt://{host}:{self.cfg.mediamtx.srt_port}"
                f"?streamid=publish:{path}:{user}:{password}"
            ),
            "host": host,
            "port": self.cfg.mediamtx.rtsp_port,
            "path": path,
            "user": user,
            "password": password,
        }

    async def test_camera_source(self, source: str) -> dict[str, Any]:
        if not source:
            return {"ok": False, "error": "source is empty"}
        ffprobe = self.cfg.paths.ffmpeg.replace("ffmpeg", "ffprobe")
        proc = await asyncio.create_subprocess_exec(
            ffprobe,
            "-hide_banner",
            "-v",
            "error",
            "-rtsp_transport",
            self.cfg.camera.transport,
            "-timeout",
            "5000000",
            "-show_entries",
            "stream=codec_name,width,height",
            "-of",
            "json",
            source,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=8)
        except asyncio.TimeoutError:
            proc.kill()
            return {"ok": False, "error": "timed out reaching camera source"}
        if proc.returncode != 0:
            return {"ok": False, "error": err.decode("utf-8", "replace").strip()[-400:]}
        import json

        try:
            data = json.loads(out.decode() or "{}")
        except ValueError:
            data = {}
        return {"ok": True, "streams": data.get("streams", [])}

    # ---------------------------------------------------------------- snapshot
    def vite_placeholder(self) -> None:  # pragma: no cover - marker only
        return None

    def settings(self) -> dict[str, Any]:
        return {
            "profile": self.preferred_profile,
            "effective_profile": self.effective_profile,
            "auto_quality": self.auto_quality,
            "composition": self.composition,
            "audio_source": self.audio_source,
            "engine": self.engine,
            "viewer_requires_pin": self.viewer_requires_pin,
            "camera_source": self.camera_source,
            "source_max_kbps": self.cfg.stream.source_max_kbps,
            "profiles": profile_choices(self.cfg),
        }

    def snapshot(self) -> dict[str, Any]:
        sources = self.source_state()
        viewers = [v.as_dict() for v in self.viewers.values()]
        uptime = round(time.monotonic() - self._started_at, 1)
        session_uptime = (
            round(time.monotonic() - self.session_started_at, 0) if self.session_started_at else 0
        )
        return {
            "time": iso_now(),
            "hostname": self.cfg.server.hostname,
            "state": self.state,
            "session": {
                "id": self.session_id,
                "started_at": session_uptime,
                "uptime_seconds": session_uptime,
                "profile": self.effective_profile,
                "preferred_profile": self.preferred_profile,
                "auto_quality": self.auto_quality,
            },
            "sources": sources,
            "compositor": self.compositor.status(),
            "mediamtx": self.mediamtx.config_status(),
            "viewers": viewers,
            "viewer_count": len(viewers),
            "network": {
                "ip": self.lan_ip,
                "cidr": lan_cidr(),
                "interfaces": lan_addresses(include_virtual=False),
                "wifi": wifi_info(),
            },
            "system": {
                "cpu_percent": round(self._cpu, 1),
                "memory_percent": round(self._mem_percent, 1),
                "memory_available_gb": round(
                    psutil.virtual_memory().available / (1024**3), 2
                )
                if self._mem_percent
                else None,
                "disk_free_gb": round(self._disk_free_gb, 1),
                "uptime_seconds": uptime,
                "processes": self._process_usage(),
            },
            "urls": self.cfg.public_urls(self.lan_ip),
            "settings": self.settings(),
            "camera_ingest": self.camera_credentials(),
            "profiles": profile_choices(self.cfg),
            "events": list(self.events)[-40:],
            "last_error": self._last_error,
            "encoder_detected": self._encoder,
            "certificate": {
                "ca_fingerprint": self.cert_info.ca_fingerprint if self.cert_info else "",
                "not_after": self.cert_info.not_after if self.cert_info else "",
                "sans": list(self.cert_info.sans) if self.cert_info else [],
            },
        }

    def _process_usage(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        handles = [
            ("mediamtx", self.mediamtx.process),
            ("compositor", self.compositor.process),
            ("aac_bridge", self.compositor.bridge),
        ]
        for name, proc in handles:
            if not proc or proc.poll() is not None:
                continue
            try:
                p = self._proc_cache.get(proc.pid)
                if p is None:
                    p = psutil.Process(proc.pid)
                    p.cpu_percent(interval=None)  # prime the counter
                    self._proc_cache[proc.pid] = p
                with p.oneshot():
                    out.append(
                        {
                            "name": name,
                            "pid": proc.pid,
                            "cpu_percent": round(p.cpu_percent(interval=None), 1),
                            "rss_mb": round(p.memory_info().rss / (1024**2), 1),
                        }
                    )
            except (psutil.Error, OSError):
                continue
        # Drop entries for processes that are gone.
        live_pids = {proc.pid for _, proc in handles if proc and proc.poll() is None}
        for pid in list(self._proc_cache):
            if pid not in live_pids:
                self._proc_cache.pop(pid, None)
        return out

    def logs(self, name: str, lines: int = 120) -> dict[str, Any]:
        allowed = {"compositor.log", "aac_bridge.log", "mediamtx.log", "classroomcast.log"}
        if name not in allowed:
            return {"ok": False, "error": "unknown log"}
        return {
            "ok": True,
            "name": name,
            "lines": tail_file(self.cfg.paths.logs / name, max(10, min(lines, 800))),
        }

    def diagnostics(self) -> dict[str, Any]:
        probes: dict[str, Any] = {}
        for name, port in (
            ("controller_http", self.cfg.server.http_port),
            ("controller_https", self.cfg.server.https_port),
            ("rtsp", self.cfg.mediamtx.rtsp_port),
            ("rtmp", self.cfg.mediamtx.rtmp_port),
            ("hls", self.cfg.mediamtx.hls_port),
            ("webrtc", self.cfg.mediamtx.webrtc_port),
            ("api", self.cfg.mediamtx.api_port),
        ):
            probes[name] = {"port": port, "listening": _port_open("127.0.0.1", port)}
        return {
            "time": iso_now(),
            "ip": self.lan_ip,
            "cidr": lan_cidr(),
            "hostname": self.cfg.server.hostname,
            "wifi": wifi_info(),
            "interfaces": lan_addresses(include_virtual=False),
            "ports": probes,
            "firewall": _ufw_status(),
            "avahi": _service_active("avahi-daemon"),
            "versions": {
                "python": _python_version(),
                "ffmpeg": _command_version(self.cfg.paths.ffmpeg),
                "mediamtx": _command_version(str(self.cfg.paths.mediamtx_binary), "--version"),
            },
            "paths": {
                "var": str(self.cfg.paths.var),
                "logs": str(self.cfg.paths.logs),
            },
            "encoders": {
                "preferred": self.cfg.stream.encoder,
                "active": self._encoder,
                "vaapi_device": self.cfg.stream.vaapi_device,
            },
            "checks": self._diagnostic_checks(),
        }

    def _diagnostic_checks(self) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []

        def add(name: str, ok: bool, detail: str, hint: str = "") -> None:
            checks.append({"name": name, "ok": ok, "detail": detail, "hint": hint})

        add(
            "MediaMTX binary",
            self.cfg.paths.mediamtx_binary.exists(),
            str(self.cfg.paths.mediamtx_binary),
            "run scripts/install.sh to download the pinned MediaMTX build",
        )
        add(
            "MediaMTX API",
            self.mediamtx.running,
            "controller API reachable" if self.mediamtx.running else "not running",
        )
        add(
            "LAN address",
            self.lan_ip != "127.0.0.1",
            self.lan_ip,
            "connect the laptop to the classroom hotspot or router",
        )
        add(
            "TLS certificate",
            bool(self.cert_info and self.cert_info.sans),
            self.cert_info.not_after if self.cert_info else "missing",
            "regenerate from the dashboard and re-trust the CA",
        )
        add(
            "Screen source",
            self.source_state()["screen"]["ready"],
            "teacher browser is publishing" if self.source_state()["screen"]["ready"] else "no publisher yet",
            "open the teacher portal and press Go Live / Share screen",
        )
        camera = self.source_state()["camera"]
        add(
            "Camera source",
            camera["ready"],
            "phone is publishing" if camera["ready"] else "no camera stream",
            "start Larix Broadcaster with the RTSP URL from this dashboard",
        )
        add(
            "HLS output",
            self.source_state()["hls"]["ready"],
            "TV fallback ready" if self.source_state()["hls"]["ready"] else "starts with the session",
        )
        return checks


def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _ufw_status() -> str:
    from .util import run

    for cmd in (["ufw", "status"], ["sudo", "-n", "ufw", "status"]):
        try:
            proc = run(cmd, timeout=4)
            text = (proc.stdout or "").strip()
            if proc.returncode == 0 and text:
                return text.splitlines()[0]
        except (OSError, Exception):
            pass
    try:
        enabled = "ENABLED=yes" in Path("/etc/ufw/ufw.conf").read_text()
        active = run(["systemctl", "is-active", "--quiet", "ufw"], timeout=3).returncode == 0
        if enabled or active:
            return "active (service)"
    except (OSError, Exception):
        pass
    return "unavailable"


def _service_active(name: str) -> bool:
    from .util import run

    try:
        proc = run(["systemctl", "is-active", "--quiet", name], timeout=3)
        return proc.returncode == 0
    except (OSError, Exception):
        return False


def _python_version() -> str:
    import platform

    return platform.python_version()


def _command_version(command: str, flag: str = "-version") -> str:
    from .util import run

    try:
        proc = run([command, flag], timeout=5)
        text = (proc.stdout or proc.stderr).strip().splitlines()
        return text[0] if text else "unknown"
    except (OSError, Exception):
        return "unavailable"
