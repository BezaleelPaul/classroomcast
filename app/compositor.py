"""FFmpeg compositor: screen + camera -> WebRTC path and HLS/TV path.

One video encode is shared. The WebRTC path carries Opus; a lightweight
second process remuxes the already-encoded video and transcodes only audio to
AAC for HLS. No Python process ever touches video frames.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config, Profile
from .util import iso_now, parse_ffmpeg_progress, run

MAX_LOG_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class Sources:
    screen: bool = False
    camera: bool = False
    screen_audio: bool = False
    camera_audio: bool = False
    camera_path: str = ""

    @property
    def any_video(self) -> bool:
        return self.screen or self.camera

    @property
    def signature(self) -> tuple[bool, bool, bool, bool, str]:
        return (self.screen, self.camera, self.screen_audio, self.camera_audio, self.camera_path)


@dataclass
class Plan:
    args: list[str]
    bridge_args: list[str]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CompositorStats:
    running: bool = False
    encoder: str = ""
    profile: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    bitrate_kbps: float = 0.0
    frame: int = 0
    drop_frames: int = 0
    speed: float = 0.0
    out_time_ms: int = 0
    started_at: float | None = None
    last_progress_at: float | None = None
    restarts: int = 0
    last_error: str | None = None
    bridge_running: bool = False
    bridge_restarts: int = 0
    sources: dict[str, bool] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "encoder": self.encoder,
            "profile": self.profile,
            "width": self.width,
            "height": self.height,
            "fps": round(self.fps, 2),
            "bitrate_kbps": round(self.bitrate_kbps, 1),
            "frame": self.frame,
            "drop_frames": self.drop_frames,
            "speed": round(self.speed, 3),
            "out_time_ms": self.out_time_ms,
            "uptime_seconds": round(time.monotonic() - self.started_at, 1) if self.started_at else 0,
            "last_progress_seconds": round(time.monotonic() - self.last_progress_at, 1) if self.last_progress_at else None,
            "restarts": self.restarts,
            "last_error": self.last_error,
            "bridge_running": self.bridge_running,
            "bridge_restarts": self.bridge_restarts,
            "sources": self.sources,
        }


def _log_encoder():
    return os.environ.get("CLASSROOMCAST_FFMPEG_LOGLEVEL", "warning")


def detect_vaapi(cfg: Config) -> bool:
    if not Path(cfg.stream.vaapi_device).exists():
        return False
    proc = run(
        [
            cfg.paths.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-vaapi_device",
            cfg.stream.vaapi_device,
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:r=1",
            "-vf",
            "format=nv12,hwupload",
            "-frames:v",
            "30",
            "-c:v",
            "h264_vaapi",
            "-profile:v",
            "main",
            "-bf",
            "0",
            "-rc_mode",
            "CQP",
            "-qp",
            "23",
            "-f",
            "null",
            "-",
        ],
        timeout=15,
    )
    return proc.returncode == 0


def _input_options(cfg: Config) -> list[str]:
    return [
        "-rtsp_transport",
        cfg.camera.transport if cfg.camera.transport in {"tcp", "udp"} else "tcp",
        "-timeout",
        "5000000",
        "-fflags",
        "+genpts+nobuffer",
        "-flags",
        "low_delay",
        "-probesize",
        "500000",
        "-analyzeduration",
        "500000",
    ]


@dataclass(frozen=True)
class InputMap:
    """FFmpeg input positions; depends on which sources are present."""

    screen: int | None = None
    camera: int | None = None

    @property
    def count(self) -> int:
        return (1 if self.screen is not None else 0) + (1 if self.camera is not None else 0)


def _input_map(sources: Sources) -> InputMap:
    index = 0
    screen = camera = None
    if sources.screen:
        screen = index
        index += 1
    if sources.camera:
        camera = index
        index += 1
    return InputMap(screen=screen, camera=camera)


def _fit(label: str, w: int, h: int, fps: int, bg: str, scaler: str = "lanczos") -> str:
    return (
        f"[{label}]fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease:flags={scaler},"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={bg},setsar=1"
    )


def _video_chain(
    cfg: Config, profile: Profile, sources: Sources, inputs: InputMap
) -> tuple[str, str]:
    """Return (filter graph, output label) using the real input positions."""
    bg = cfg.stream.background
    w, h, fps = profile.width, profile.height, profile.fps
    pip_h = max(64, min(cfg.stream.pip_height, h // 2))
    margin = cfg.stream.pip_margin
    border = cfg.stream.pip_border

    if sources.screen and inputs.screen is not None:
        base = _fit(f"{inputs.screen}:v", w, h, fps, bg, cfg.stream.scaler)
    else:
        base = ""

    if sources.screen and sources.camera and cfg.stream.composition == "pip":
        assert inputs.screen is not None and inputs.camera is not None
        pip = (
            f"[{inputs.camera}:v]fps={fps},scale=-2:{pip_h}:force_original_aspect_ratio=decrease:flags={cfg.stream.scaler},setsar=1,"
            f"pad=iw+2*{border}:ih+2*{border}:{border}:{border}:color=0x2f81f7[pip]"
        )
        graph = (
            f"{base}[base];{pip};"
            f"[base][pip]overlay={w}-w-{margin}:{h}-h-{margin}:shortest=1,format=yuv420p[vout]"
        )
        return graph, "[vout]"

    if sources.screen and inputs.screen is not None:
        return f"{base},format=yuv420p[vout]", "[vout]"
    assert inputs.camera is not None
    camera_chain = _fit(f"{inputs.camera}:v", w, h, fps, bg, cfg.stream.scaler)
    return f"{camera_chain},format=yuv420p[vout]", "[vout]"


def _audio_plan(
    cfg: Config, sources: Sources, inputs: InputMap
) -> tuple[list[str], str, int]:
    """Return extra inputs, audio filter graph, and input index for silent audio."""
    mode = cfg.stream.audio_source
    screen_a = sources.screen_audio and inputs.screen is not None
    camera_a = sources.camera_audio and inputs.camera is not None
    if mode == "auto":
        mode = "camera" if camera_a else ("screen" if screen_a else "silent")
    if mode == "camera" and not camera_a:
        mode = "screen" if screen_a else "silent"
    if mode == "screen" and not screen_a:
        mode = "camera" if camera_a else "silent"
    if mode == "mix" and not (camera_a and screen_a):
        mode = "camera" if camera_a else ("screen" if screen_a else "silent")

    layout = "mono" if cfg.stream.audio_channels == 1 else "stereo"
    extra: list[str] = []
    if mode == "silent":
        extra = ["-f", "lavfi", "-i", f"anullsrc=channel_layout={layout}:sample_rate=48000"]
        return extra, "", inputs.count
    if mode == "mix":
        assert inputs.screen is not None and inputs.camera is not None
        graph = (
            f"[{inputs.camera}:a][{inputs.screen}:a]"
            f"amix=inputs=2:duration=longest:dropout_transition=2:normalize=0,"
            f"alimiter=limit=0.95,aresample=async=1:first_pts=0,"
            f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts={layout}[aout]"
        )
        return extra, graph, -1
    index = inputs.camera if mode == "camera" else inputs.screen
    assert index is not None
    graph = (
        f"[{index}:a]aresample=async=1:first_pts=0,"
        f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts={layout}[aout]"
    )
    return extra, graph, -1


def _encoder_args(cfg: Config, profile: Profile, encoder: str) -> list[str]:
    gop = max(1, profile.fps * cfg.stream.keyint_seconds)
    if encoder == "vaapi":
        # This driver (Intel HD 620 / iHD) exposes only CQP rate control.
        # CQP keeps CPU low and quality predictable; the bridge still caps
        # network cost because HLS copies the same encoded video.
        qp = {"low": 27, "balanced": 23, "high": 20}.get(profile.name, 23)
        return [
            "-vaapi_device",
            cfg.stream.vaapi_device,
            "-c:v",
            "h264_vaapi",
            "-profile:v",
            "main",
            "-bf",
            "0",
            "-g",
            str(gop),
            "-rc_mode",
            "CQP",
            "-qp",
            str(qp),
            "-quality",
            "4",
        ]
    return [
        "-c:v",
        "libx264",
        "-preset",
        cfg.stream.x264_preset,
        "-tune",
        "zerolatency",
        "-x264-params",
        "repeat-headers=1",
        "-profile:v",
        "main",
        "-level",
        "4.0",
        "-bf",
        "0",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        "-b:v",
        f"{profile.bitrate_kbps}k",
        "-maxrate",
        f"{profile.maxrate_kbps}k",
        "-bufsize",
        f"{profile.bufsize_kbps}k",
        "-pix_fmt",
        "yuv420p",
    ]


def build_plan(
    cfg: Config,
    profile: Profile,
    sources: Sources,
    encoder: str,
    *,
    live_url: str,
    hls_url: str,
) -> Plan:
    if not sources.any_video:
        raise ValueError("no video source")

    inputs: list[str] = []
    input_urls: list[str] = []
    if sources.screen:
        input_urls.append(live_url.rsplit("/", 1)[0] + f"/{cfg.mediamtx.screen_path}")
    if sources.camera:
        input_urls.append(
            live_url.rsplit("/", 1)[0] + f"/{sources.camera_path or cfg.mediamtx.camera_path}"
        )

    for url in input_urls:
        inputs += _input_options(cfg) + ["-i", url]

    input_map = _input_map(sources)
    video_graph, video_label = _video_chain(cfg, profile, sources, input_map)
    extra_inputs, audio_graph, silent_index = _audio_plan(cfg, sources, input_map)
    inputs += extra_inputs

    if silent_index >= 0:
        filters = video_graph
        audio_map = f"{silent_index}:a"
        audio_filter = None
    else:
        filters = video_graph + ";" + audio_graph
        audio_map = "[aout]"
        audio_filter = None

    if encoder == "vaapi":
        filters = filters.replace(",format=yuv420p[vout]", ",format=nv12,hwupload[vout]")

    args = [
        cfg.paths.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        _log_encoder(),
        "-progress",
        "pipe:1",
        "-nostats",
        *inputs,
        "-filter_complex",
        filters,
        "-map",
        video_label,
        "-map",
        audio_map,
        *_encoder_args(cfg, profile, encoder),
        "-c:a",
        "libopus",
        "-b:a",
        f"{profile.audio_kbps}k",
        "-ar",
        "48000",
        "-ac",
        str(cfg.stream.audio_channels),
        "-application",
        "lowdelay",
        "-frame_duration",
        "20",
        "-max_muxing_queue_size",
        "1024",
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        live_url,
    ]

    bridge_args = [
        cfg.paths.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        _log_encoder(),
        "-rtsp_transport",
        "tcp",
        "-timeout",
        "5000000",
        "-fflags",
        "+genpts",
        "-i",
        live_url,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-af",
        "aresample=async=1:first_pts=0",
        "-b:a",
        f"{cfg.stream.hls_audio_kbps}k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-max_muxing_queue_size",
        "1024",
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        hls_url,
    ]
    return Plan(
        args=args,
        bridge_args=bridge_args,
        metadata={
            "encoder": encoder,
            "profile": profile.name,
            "width": profile.width,
            "height": profile.height,
            "fps": profile.fps,
            "bitrate_kbps": profile.bitrate_kbps,
            "sources": {"screen": sources.screen, "camera": sources.camera},
        },
    )


class Compositor:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.process: subprocess.Popen[bytes] | None = None
        self.bridge: subprocess.Popen[bytes] | None = None
        self.stats = CompositorStats()
        self._plan: Plan | None = None
        self._signature: tuple[Any, ...] | None = None
        self._stopping = False
        self._log_handle: Any = None
        self._bridge_log_handle: Any = None
        self._reader_threads: list[threading.Thread] = []
        self._lock = asyncio.Lock()
        self._last_start_attempt = 0.0
        self._last_bridge_attempt = 0.0
        self._pending_signature: tuple[Any, ...] | None = None
        self._pending_since = 0.0

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def set_options(self, *, audio_source: str | None = None, composition: str | None = None) -> None:
        """Apply runtime options without recreating the process."""
        from dataclasses import replace

        stream = replace(
            self.cfg.stream,
            audio_source=audio_source or self.cfg.stream.audio_source,
            composition=composition or self.cfg.stream.composition,
        )
        self.cfg = replace(self.cfg, stream=stream)

    @property
    def live_url(self) -> str:
        return f"rtsp://127.0.0.1:{self.cfg.mediamtx.rtsp_port}/{self.cfg.mediamtx.live_path}"

    @property
    def hls_url(self) -> str:
        return f"rtsp://127.0.0.1:{self.cfg.mediamtx.rtsp_port}/{self.cfg.mediamtx.hls_path}"

    def _open_log(self, name: str):
        path = self.cfg.paths.logs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
                path.replace(path.with_suffix(path.suffix + ".1"))
        except OSError:
            pass
        handle = path.open("ab", buffering=0)
        handle.write(f"\n===== {iso_now()} =====\n".encode())
        return handle

    async def start(self, sources: Sources, profile: Profile, encoder: str) -> bool:
        async with self._lock:
            self._stopping = False
            await self._stop_locked()
            self._plan = build_plan(
                self.cfg,
                profile,
                sources,
                encoder,
                live_url=self.live_url,
                hls_url=self.hls_url,
            )
            self.stats.encoder = encoder
            self.stats.profile = profile.name
            self.stats.width = profile.width
            self.stats.height = profile.height
            self.stats.sources = {"screen": sources.screen, "camera": sources.camera}
            self._log_handle = self._open_log("compositor.log")
            try:
                self.process = subprocess.Popen(
                    self._plan.args,
                    cwd=str(self.cfg.root),
                    stdout=subprocess.PIPE,
                    stderr=self._log_handle,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                    bufsize=1,
                )
            except OSError as exc:
                self.stats.last_error = f"could not start FFmpeg: {exc}"
                return False
            self.stats.running = True
            if self.stats.started_at is not None:
                self.stats.restarts += 1
            self.stats.started_at = time.monotonic()
            self.stats.last_progress_at = None
            self.stats.last_error = None
            self._signature = (
                sources.signature,
                profile.name,
                encoder,
                self.cfg.stream.audio_source,
                self.cfg.stream.composition,
                self.cfg.stream.pip_height,
                self.cfg.stream.pip_margin,
            )
            self._last_start_attempt = time.monotonic()
            thread = threading.Thread(target=self._read_progress, args=(self.process,), daemon=True)
            thread.start()
            self._reader_threads = [thread]
            # Give FFmpeg a moment to fail fast (bad codec/filter), then start bridge.
            await asyncio.sleep(0.4)
            if self.process.poll() is not None:
                self.stats.last_error = self._tail_compositor_error()
                self.stats.running = False
                return False
            await self._start_bridge()
            return True

    async def _start_bridge(self) -> bool:
        if not self.running:
            return False
        if self.bridge and self.bridge.poll() is None:
            return True
        self._bridge_log_handle = self._open_log("aac_bridge.log")
        assert self._plan is not None
        try:
            self.bridge = subprocess.Popen(
                self._plan.bridge_args,
                cwd=str(self.cfg.root),
                stdout=subprocess.DEVNULL,
                stderr=self._bridge_log_handle,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            self.stats.bridge_running = False
            self.stats.last_error = f"could not start AAC bridge: {exc}"
            return False
        self.stats.bridge_running = True
        self.stats.bridge_restarts += 1
        self._last_bridge_attempt = time.monotonic()
        return True

    def _read_progress(self, proc: subprocess.Popen[bytes]) -> None:
        if not proc.stdout:
            return
        for raw in iter(proc.stdout.readline, b""):
            try:
                line = raw.decode("utf-8", "replace").strip()
            except Exception:
                continue
            values = parse_ffmpeg_progress(line)
            if not values:
                continue
            now = time.monotonic()
            if "frame" in values:
                self.stats.frame = int(values["frame"])
                self.stats.last_progress_at = now
            if "fps" in values:
                self.stats.fps = float(values["fps"])
            if "bitrate_kbps" in values:
                self.stats.bitrate_kbps = float(values["bitrate_kbps"])
            if "drop_frames" in values:
                self.stats.drop_frames = int(values["drop_frames"])
            if "speed" in values:
                self.stats.speed = float(values["speed"])
            if "out_time_ms" in values:
                self.stats.out_time_ms = int(values["out_time_ms"])
        try:
            proc.stdout.close()
        except OSError:
            pass

    def _tail_compositor_error(self) -> str:
        path = self.cfg.paths.logs / "compositor.log"
        try:
            lines = path.read_text(errors="replace").splitlines()[-12:]
            return " | ".join(line for line in lines if line.strip())[-1200:]
        except OSError:
            return "FFmpeg exited"

    async def ensure(self, sources: Sources, profile: Profile, encoder: str) -> bool:
        if not sources.any_video:
            await self.stop("no sources")
            self._pending_signature = None
            return False
        signature = (
            sources.signature,
            profile.name,
            encoder,
            self.cfg.stream.audio_source,
            self.cfg.stream.composition,
            self.cfg.stream.pip_height,
            self.cfg.stream.pip_margin,
        )
        if not self.running:
            self._pending_signature = None
            if time.monotonic() - self._last_start_attempt < self.cfg.stream.reconnect_delay_seconds:
                return False
            return await self.start(sources, profile, encoder)
        if signature != self._signature:
            # Sources appear and their track list settles over a second or two
            # after a browser starts publishing. Debounce so a transient
            # "audio not ready yet" does not restart the encoder, kill the AAC
            # bridge and stall HLS for every TV.
            now = time.monotonic()
            if self._pending_signature != signature:
                self._pending_signature = signature
                self._pending_since = now
            if now - self._pending_since < 1.5:
                return True
            self._pending_signature = None
            await self.stop("sources or profile changed")
            return await self.start(sources, profile, encoder)
        self._pending_signature = None
        # Supervise the AAC bridge independently.
        if not self.bridge or self.bridge.poll() is not None:
            self.stats.bridge_running = False
            if time.monotonic() - self._last_bridge_attempt >= 2.0:
                await self._start_bridge()
        self.stats.running = True
        self.stats.sources = {"screen": sources.screen, "camera": sources.camera}
        # A stalled encoder is worse than a quick restart.
        if self.stats.last_progress_at and time.monotonic() - self.stats.last_progress_at > 12:
            self.stats.last_error = "FFmpeg stopped producing frames for 12s"
            await self.stop("stalled encoder")
            return False
        return True

    async def restart(self, sources: Sources, profile: Profile, encoder: str) -> bool:
        await self.stop("manual restart")
        return await self.start(sources, profile, encoder)

    async def stop(self, reason: str = "") -> None:
        async with self._lock:
            await self._stop_locked(reason)

    async def _stop_locked(self, reason: str = "") -> None:
        self._stopping = True
        for attr in ("bridge", "process"):
            proc: subprocess.Popen[bytes] | None = getattr(self, attr)
            setattr(self, attr, None)
            if proc and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    proc.terminate()
                for _ in range(30):
                    if proc.poll() is not None:
                        break
                    await asyncio.sleep(0.1)
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        proc.kill()
                    await asyncio.sleep(0.2)
        for handle_attr in ("_log_handle", "_bridge_log_handle"):
            handle = getattr(self, handle_attr)
            if handle:
                try:
                    handle.write(f"===== stop {reason} {iso_now()} =====\n".encode())
                    handle.close()
                except OSError:
                    pass
                setattr(self, handle_attr, None)
        self.stats.running = False
        self.stats.bridge_running = False
        self.stats.last_progress_at = None
        self._signature = None
        self._pending_signature = None
        self._last_start_attempt = 0.0

    def status(self) -> dict[str, Any]:
        data = self.stats.as_dict()
        data["pid"] = self.process.pid if self.process and self.process.poll() is None else None
        data["bridge_pid"] = self.bridge.pid if self.bridge and self.bridge.poll() is None else None
        return data
