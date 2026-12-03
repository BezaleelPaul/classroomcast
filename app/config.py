"""Configuration loading and validation for ClassroomCast.

Static deployment configuration lives in ``config/classroomcast.toml``.
Runtime-mutable settings (profile, camera URL, session state) live in SQLite.
No configuration value is fetched from the network.
"""

from __future__ import annotations

import ipaddress
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROJECT_ROOT = Path(os.environ.get("CLASSROOMCAST_ROOT", Path(__file__).resolve().parent.parent))
CONFIG_PATH = Path(os.environ.get("CLASSROOMCAST_CONFIG", PROJECT_ROOT / "config" / "classroomcast.toml"))

PRIVATE_NETWORKS = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")


class ConfigError(ValueError):
    """Raised when configuration is invalid."""


@dataclass(frozen=True)
class Profile:
    name: str
    width: int
    height: int
    fps: int
    bitrate_kbps: int
    audio_kbps: int = 64

    @property
    def maxrate_kbps(self) -> int:
        return int(self.bitrate_kbps * 1.15)

    @property
    def bufsize_kbps(self) -> int:
        return self.bitrate_kbps * 2

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "bitrate_kbps": self.bitrate_kbps,
            "maxrate_kbps": self.maxrate_kbps,
        }


DEFAULT_PROFILES: dict[str, Profile] = {
    "low": Profile("low", 960, 540, 25, 1200),
    "balanced": Profile("balanced", 1280, 720, 30, 2800),
    "high": Profile("high", 1920, 1080, 30, 5000),
}
PROFILE_ORDER = ("low", "balanced", "high")


@dataclass(frozen=True)
class ServerConfig:
    bind: str = "0.0.0.0"
    http_port: int = 8090
    https_port: int = 8443
    hostname: str = "classroomcast.local"
    allowed_networks: tuple[str, ...] = PRIVATE_NETWORKS
    viewer_requires_pin: bool = False
    session_auto_stop_minutes: int = 0
    auth_ttl_hours: int = 12


@dataclass(frozen=True)
class StreamConfig:
    engine: str = "ffmpeg"  # ffmpeg | obs
    profile: str = "balanced"
    auto_quality: bool = True
    encoder: str = "auto"  # auto | vaapi | x264
    composition: str = "pip"  # pip | screen | camera
    pip_height: int = 200
    pip_margin: int = 16
    pip_border: int = 4
    background: str = "0x0b0f14"
    audio_source: str = "auto"  # auto | camera | screen | mix | silent
    audio_kbps: int = 64
    audio_channels: int = 1
    keyint_seconds: int = 2
    vaapi_device: str = "/dev/dri/renderD128"
    x264_preset: str = "veryfast"
    scaler: str = "lanczos"  # lanczos | bicubic | bilinear
    source_max_kbps: int = 6000  # browser WHIP screen ceiling on the LAN
    hls_audio_kbps: int = 96
    reconnect_delay_seconds: int = 2


@dataclass(frozen=True)
class CameraConfig:
    source: str = ""  # empty means accept a push from the phone
    transport: str = "tcp"
    publish_user: str = "camera"
    publish_password: str = ""
    path: str = "camera"


@dataclass(frozen=True)
class MediamtxConfig:
    rtsp_port: int = 8554
    rtmp_port: int = 1935
    hls_port: int = 8888
    webrtc_port: int = 8889
    api_port: int = 9997
    srt_port: int = 8890
    webrtc_udp_port: int = 8189
    hls_variant: str = "mpegts"
    hls_segment_seconds: int = 1
    screen_path: str = "teacher_screen"
    teacher_cam_path: str = "teacher_cam"
    camera_path: str = "camera"
    live_path: str = "live"
    hls_path: str = "live_hls"


@dataclass(frozen=True)
class PathsConfig:
    var: Path = field(default_factory=lambda: PROJECT_ROOT / "var")
    mediamtx_binary: Path = field(default_factory=lambda: PROJECT_ROOT / "bin" / "mediamtx")
    ffmpeg: str = "ffmpeg"

    @property
    def logs(self) -> Path:
        return self.var / "logs"

    @property
    def run(self) -> Path:
        return self.var / "run"

    @property
    def certs(self) -> Path:
        return self.var / "certs"

    @property
    def db(self) -> Path:
        return self.var / "classroomcast.db"

    @property
    def mediamtx_config(self) -> Path:
        return self.var / "mediamtx.yml"

    @property
    def pin_file(self) -> Path:
        return self.var / "pin.txt"

    @property
    def secret_file(self) -> Path:
        return self.var / "secret.key"


@dataclass(frozen=True)
class Config:
    root: Path = PROJECT_ROOT
    server: ServerConfig = field(default_factory=ServerConfig)
    stream: StreamConfig = field(default_factory=StreamConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    mediamtx: MediamtxConfig = field(default_factory=MediamtxConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    profiles: dict[str, Profile] = field(default_factory=lambda: dict(DEFAULT_PROFILES))
    source_path: Path | None = None

    @property
    def profile(self) -> Profile:
        return self.profiles[self.stream.profile]

    def with_profile(self, name: str) -> "Config":
        if name not in self.profiles:
            raise ConfigError(f"unknown profile: {name}")
        return replace(self, stream=replace(self.stream, profile=name))

    def with_camera_source(self, source: str) -> "Config":
        return replace(self, camera=replace(self.camera, source=source))

    def ensure_dirs(self) -> None:
        for path in (
            self.paths.var,
            self.paths.logs,
            self.paths.run,
            self.paths.certs,
            self.root / "config",
        ):
            path.mkdir(parents=True, exist_ok=True)

    def public_urls(self, host: str | None = None) -> dict[str, str]:
        h = host or self.server.hostname
        return {
            "landing": f"https://{h}:{self.server.https_port}/",
            "teacher": f"https://{h}:{self.server.https_port}/teacher",
            "dashboard": f"https://{h}:{self.server.https_port}/dashboard",
            "viewer": f"http://{h}:{self.server.http_port}/tv",
            "viewer_https": f"https://{h}:{self.server.https_port}/tv",
            "hls": f"http://{h}:{self.mediamtx.hls_port}/{self.mediamtx.hls_path}/index.m3u8",
            "webrtc": f"http://{h}:{self.server.http_port}/tv",
            "rtsp": f"rtsp://{h}:{self.mediamtx.rtsp_port}/{self.mediamtx.live_path}",
            "ca": f"https://{h}:{self.server.https_port}/ca.crt",
        }


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table")
    return value


def _int(value: Any, name: str, minimum: int, maximum: int) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if not minimum <= out <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return out


def _str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be a string")
    return value.strip()


def _bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be true or false")
    return value


def _resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (root / p)


def load_config(path: Path | str | None = None, *, root: Path | None = None) -> Config:
    root = Path(root) if root else PROJECT_ROOT
    cfg_path = Path(path) if path else CONFIG_PATH
    raw: dict[str, Any] = {}
    if cfg_path.exists():
        with cfg_path.open("rb") as fh:
            raw = tomllib.load(fh)
    elif path is not None:
        raise ConfigError(f"configuration file not found: {cfg_path}")

    srv = _section(raw, "server")
    st = _section(raw, "stream")
    cam = _section(raw, "camera")
    mtx = _section(raw, "mediamtx")
    paths_raw = _section(raw, "paths")
    prof_raw = _section(raw, "profiles")

    profiles = dict(DEFAULT_PROFILES)
    for name, values in prof_raw.items():
        if not isinstance(values, dict):
            raise ConfigError(f"[profiles.{name}] must be a table")
        base = profiles.get(name)
        profiles[name] = Profile(
            name=name,
            width=_int(values.get("width", base.width if base else 1280), f"profiles.{name}.width", 160, 3840),
            height=_int(values.get("height", base.height if base else 720), f"profiles.{name}.height", 120, 2160),
            fps=_int(values.get("fps", base.fps if base else 30), f"profiles.{name}.fps", 1, 60),
            bitrate_kbps=_int(
                values.get("bitrate_kbps", base.bitrate_kbps if base else 2500),
                f"profiles.{name}.bitrate_kbps",
                100,
                40000,
            ),
            audio_kbps=_int(
                values.get("audio_kbps", base.audio_kbps if base else 64),
                f"profiles.{name}.audio_kbps",
                16,
                256,
            ),
        )

    networks = srv.get("allowed_networks", list(PRIVATE_NETWORKS))
    if not isinstance(networks, list) or not networks:
        raise ConfigError("server.allowed_networks must be a non-empty list")
    checked_networks: list[str] = []
    for net in networks:
        try:
            checked_networks.append(str(ipaddress.ip_network(str(net), strict=False)))
        except ValueError as exc:
            raise ConfigError(f"invalid network in server.allowed_networks: {net}") from exc

    server = ServerConfig(
        bind=_str(srv.get("bind", "0.0.0.0"), "server.bind"),
        http_port=_int(srv.get("http_port", 8090), "server.http_port", 1, 65535),
        https_port=_int(srv.get("https_port", 8443), "server.https_port", 1, 65535),
        hostname=_str(srv.get("hostname", "classroomcast.local"), "server.hostname").rstrip("."),
        allowed_networks=tuple(checked_networks),
        viewer_requires_pin=_bool(srv.get("viewer_requires_pin", False), "server.viewer_requires_pin"),
        session_auto_stop_minutes=_int(
            srv.get("session_auto_stop_minutes", 0), "server.session_auto_stop_minutes", 0, 1440
        ),
        auth_ttl_hours=_int(srv.get("auth_ttl_hours", 12), "server.auth_ttl_hours", 1, 168),
    )
    if server.http_port == server.https_port:
        raise ConfigError("server.http_port and server.https_port must differ")
    if not server.hostname or "://" in server.hostname or "/" in server.hostname:
        raise ConfigError("server.hostname must be a bare hostname")

    profile = _str(st.get("profile", "balanced"), "stream.profile")
    if profile not in profiles:
        raise ConfigError(f"stream.profile must be one of: {', '.join(profiles)}")
    engine = _str(st.get("engine", "ffmpeg"), "stream.engine")
    if engine not in {"ffmpeg", "obs"}:
        raise ConfigError("stream.engine must be 'ffmpeg' or 'obs'")
    encoder = _str(st.get("encoder", "auto"), "stream.encoder")
    if encoder not in {"auto", "vaapi", "x264"}:
        raise ConfigError("stream.encoder must be auto, vaapi or x264")
    composition = _str(st.get("composition", "pip"), "stream.composition")
    if composition not in {"pip", "screen", "camera"}:
        raise ConfigError("stream.composition must be pip, screen or camera")
    audio_source = _str(st.get("audio_source", "auto"), "stream.audio_source")
    if audio_source not in {"auto", "camera", "screen", "mix", "silent"}:
        raise ConfigError("stream.audio_source must be auto, camera, screen, mix or silent")
    scaler = _str(st.get("scaler", "lanczos"), "stream.scaler")
    if scaler not in {"lanczos", "bicubic", "bilinear"}:
        raise ConfigError("stream.scaler must be lanczos, bicubic or bilinear")

    stream = StreamConfig(
        engine=engine,
        profile=profile,
        auto_quality=_bool(st.get("auto_quality", True), "stream.auto_quality"),
        encoder=encoder,
        composition=composition,
        pip_height=_int(st.get("pip_height", 200), "stream.pip_height", 80, 1080),
        pip_margin=_int(st.get("pip_margin", 16), "stream.pip_margin", 0, 200),
        pip_border=_int(st.get("pip_border", 4), "stream.pip_border", 0, 20),
        background=_str(st.get("background", "0x0b0f14"), "stream.background"),
        audio_source=audio_source,
        audio_kbps=_int(st.get("audio_kbps", 64), "stream.audio_kbps", 16, 256),
        audio_channels=_int(st.get("audio_channels", 1), "stream.audio_channels", 1, 2),
        keyint_seconds=_int(st.get("keyint_seconds", 2), "stream.keyint_seconds", 1, 10),
        vaapi_device=_str(st.get("vaapi_device", "/dev/dri/renderD128"), "stream.vaapi_device"),
        x264_preset=_str(st.get("x264_preset", "veryfast"), "stream.x264_preset"),
        scaler=scaler,
        source_max_kbps=_int(st.get("source_max_kbps", 6000), "stream.source_max_kbps", 1000, 20000),
        hls_audio_kbps=_int(st.get("hls_audio_kbps", 96), "stream.hls_audio_kbps", 32, 256),
        reconnect_delay_seconds=_int(
            st.get("reconnect_delay_seconds", 2), "stream.reconnect_delay_seconds", 1, 30
        ),
    )

    source = _str(cam.get("source", ""), "camera.source")
    if source:
        parsed = urlparse(source)
        if parsed.scheme not in {"rtsp", "rtsps", "rtmp", "rtmps", "srt", "http", "https", "udp", "unix"}:
            raise ConfigError("camera.source must use rtsp, rtmp, srt, http, udp or unix")
    transport = _str(cam.get("transport", "tcp"), "camera.transport")
    if transport not in {"tcp", "udp"}:
        raise ConfigError("camera.transport must be tcp or udp")
    camera = CameraConfig(
        source=source,
        transport=transport,
        publish_user=_str(cam.get("publish_user", "camera"), "camera.publish_user"),
        publish_password=_str(cam.get("publish_password", ""), "camera.publish_password"),
        path=_str(cam.get("path", "camera"), "camera.path"),
    )
    if not camera.publish_user:
        raise ConfigError("camera.publish_user must not be empty")

    hls_variant = _str(mtx.get("hls_variant", "mpegts"), "mediamtx.hls_variant")
    if hls_variant not in {"mpegts", "fmp4", "lowLatency"}:
        raise ConfigError("mediamtx.hls_variant must be mpegts, fmp4 or lowLatency")
    mediamtx = MediamtxConfig(
        rtsp_port=_int(mtx.get("rtsp_port", 8554), "mediamtx.rtsp_port", 1, 65535),
        rtmp_port=_int(mtx.get("rtmp_port", 1935), "mediamtx.rtmp_port", 1, 65535),
        hls_port=_int(mtx.get("hls_port", 8888), "mediamtx.hls_port", 1, 65535),
        webrtc_port=_int(mtx.get("webrtc_port", 8889), "mediamtx.webrtc_port", 1, 65535),
        api_port=_int(mtx.get("api_port", 9997), "mediamtx.api_port", 1, 65535),
        srt_port=_int(mtx.get("srt_port", 8890), "mediamtx.srt_port", 1, 65535),
        webrtc_udp_port=_int(mtx.get("webrtc_udp_port", 8189), "mediamtx.webrtc_udp_port", 1, 65535),
        hls_variant=hls_variant,
        hls_segment_seconds=_int(
            mtx.get("hls_segment_seconds", 1), "mediamtx.hls_segment_seconds", 1, 10
        ),
        screen_path=_str(mtx.get("screen_path", "teacher_screen"), "mediamtx.screen_path"),
        teacher_cam_path=_str(mtx.get("teacher_cam_path", "teacher_cam"), "mediamtx.teacher_cam_path"),
        camera_path=_str(mtx.get("camera_path", "camera"), "mediamtx.camera_path"),
        live_path=_str(mtx.get("live_path", "live"), "mediamtx.live_path"),
        hls_path=_str(mtx.get("hls_path", "live_hls"), "mediamtx.hls_path"),
    )
    mtx_ports = [
        mediamtx.rtsp_port,
        mediamtx.rtmp_port,
        mediamtx.hls_port,
        mediamtx.webrtc_port,
        mediamtx.api_port,
        mediamtx.srt_port,
        mediamtx.webrtc_udp_port,
    ]
    if len(set(mtx_ports)) != len(mtx_ports):
        raise ConfigError("all mediamtx ports must be distinct")
    if server.http_port in mtx_ports or server.https_port in mtx_ports:
        raise ConfigError("controller ports must not collide with MediaMTX ports")

    var_dir = _resolve(root, _str(paths_raw.get("var", "var"), "paths.var"))
    binary = _resolve(root, _str(paths_raw.get("mediamtx_binary", "bin/mediamtx"), "paths.mediamtx_binary"))
    ffmpeg = _str(paths_raw.get("ffmpeg", "ffmpeg"), "paths.ffmpeg")
    paths = PathsConfig(var=var_dir, mediamtx_binary=binary, ffmpeg=ffmpeg)

    cfg = Config(
        root=root,
        server=server,
        stream=stream,
        camera=camera,
        mediamtx=mediamtx,
        paths=paths,
        profiles=profiles,
        source_path=cfg_path if cfg_path.exists() else None,
    )
    return cfg


def profile_choices(cfg: Config) -> list[dict[str, Any]]:
    return [cfg.profiles[name].as_dict() for name in PROFILE_ORDER if name in cfg.profiles]
