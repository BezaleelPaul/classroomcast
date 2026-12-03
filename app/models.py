"""Request/response models for the local control API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    pin: str = Field(min_length=4, max_length=8)
    scope: Literal["admin", "viewer"] = "admin"


class ProfileRequest(BaseModel):
    profile: Literal["low", "balanced", "high"]


class AutoQualityRequest(BaseModel):
    enabled: bool


class CameraSourceRequest(BaseModel):
    source: str = Field(default="", max_length=2048)

    @field_validator("source")
    @classmethod
    def clean(cls, value: str) -> str:
        value = value.strip()
        if value and not value.split(":", 1)[0] in {"rtsp", "rtsps", "rtmp", "rtmps", "srt", "http", "https", "udp", "unix"}:
            raise ValueError("source must be an rtsp, rtmp, srt, http, udp or unix URL")
        return value


class AudioSourceRequest(BaseModel):
    source: Literal["auto", "camera", "screen", "mix", "silent"]


class EngineRequest(BaseModel):
    engine: Literal["ffmpeg", "obs"]


class ViewerHeartbeat(BaseModel):
    id: str = Field(min_length=4, max_length=64)
    mode: Literal["webrtc", "hls", "native"] = "webrtc"
    rtt_ms: float | None = Field(default=None, ge=0, le=60000)
    bitrate_kbps: float | None = Field(default=None, ge=0, le=100000)
    loss_pct: float | None = Field(default=None, ge=0, le=100)
    jitter_ms: float | None = Field(default=None, ge=0, le=60000)
    stalls: int | None = Field(default=None, ge=0, le=1000000)
    width: int | None = Field(default=None, ge=0, le=10000)
    height: int | None = Field(default=None, ge=0, le=10000)
    fps: float | None = Field(default=None, ge=0, le=240)
    latency_ms: float | None = Field(default=None, ge=0, le=120000)
    muted: bool = True
    user_agent: str = Field(default="", max_length=400)


class ViewerEvent(BaseModel):
    id: str = Field(min_length=4, max_length=64)
    event: str = Field(min_length=1, max_length=64)
    detail: dict[str, Any] = Field(default_factory=dict)


class CameraTestRequest(BaseModel):
    source: str = Field(min_length=1, max_length=2048)


class CertRegenerateRequest(BaseModel):
    force: bool = False
