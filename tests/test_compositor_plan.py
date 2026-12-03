"""Filter-graph and encoder planning.

These tests caught a real bug where a camera-only plan read input 0 even when
the screen was input 0. They do not start FFmpeg.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.compositor import Sources, build_plan


def plan(cfg, sources: Sources, encoder: str = "x264", profile: str = "balanced"):
    return build_plan(
        cfg,
        cfg.profiles[profile],
        sources,
        encoder,
        live_url="rtsp://127.0.0.1:8554/live",
        hls_url="rtsp://127.0.0.1:8554/live_hls",
    )


def test_screen_and_camera_pip_uses_correct_indices(cfg):
    p = plan(cfg, Sources(screen=True, camera=True))
    graph = p.args[p.args.index("-filter_complex") + 1]
    assert "[0:v]" in graph and "[1:v]" in graph
    assert "overlay=" in graph
    assert "[0:v]" in graph.split(";")[0]


def test_camera_only_reads_input_zero(cfg):
    p = plan(cfg, Sources(camera=True, camera_path="camera"))
    graph = p.args[p.args.index("-filter_complex") + 1]
    assert "[0:v]" in graph
    assert "[1:v]" not in graph
    urls = [a for a in p.args if a.startswith("rtsp://")]
    assert urls == ["rtsp://127.0.0.1:8554/camera", "rtsp://127.0.0.1:8554/live"]


def test_screen_only_ignores_camera_url(cfg):
    p = plan(cfg, Sources(screen=True), profile="low")
    urls = [a for a in p.args if a.startswith("rtsp://")]
    assert urls[0] == "rtsp://127.0.0.1:8554/teacher_screen"
    graph = p.args[p.args.index("-filter_complex") + 1]
    assert "scale=960:540" in graph


def test_missing_video_raises(cfg):
    with pytest.raises(ValueError):
        plan(cfg, Sources())


def test_silent_audio_uses_extra_lavfi_input(cfg):
    silent = replace(cfg, stream=replace(cfg.stream, audio_source="silent"))
    p = build_plan(
        silent,
        silent.profiles["balanced"],
        Sources(screen=True),
        "x264",
        live_url="rtsp://127.0.0.1:8554/live",
        hls_url="rtsp://127.0.0.1:8554/live_hls",
    )
    assert "anullsrc" in " ".join(p.args)
    # screen is input 0, the silent generator is input 1
    maps = [p.args[i + 1] for i, a in enumerate(p.args) if a == "-map"]
    assert maps[-1] == "1:a"


def test_audio_mix_requires_both_tracks(cfg):
    mixed = replace(cfg, stream=replace(cfg.stream, audio_source="mix"))
    p = build_plan(
        mixed,
        mixed.profiles["balanced"],
        Sources(screen=True, camera=True, screen_audio=True, camera_audio=True),
        "x264",
        live_url="rtsp://127.0.0.1:8554/live",
        hls_url="rtsp://127.0.0.1:8554/live_hls",
    )
    graph = p.args[p.args.index("-filter_complex") + 1]
    assert "amix=inputs=2" in graph
    assert "[1:a][0:a]" in graph


def test_vaapi_uses_cqp_and_hwupload(cfg):
    p = plan(cfg, Sources(screen=True, camera=True), encoder="vaapi")
    args = " ".join(p.args)
    assert "h264_vaapi" in args
    assert "-rc_mode CQP" in args
    assert "format=nv12,hwupload" in args
    assert "libx264" not in args


def test_x264_repeats_headers_for_webrtc(cfg):
    p = plan(cfg, Sources(screen=True), encoder="x264")
    args = " ".join(p.args)
    assert "libx264" in args
    assert "repeat-headers=1" in args
    assert "-bf 0" in args


def test_profiles_control_resolution_and_bitrate(cfg):
    low = plan(cfg, Sources(screen=True), profile="low")
    high = plan(cfg, Sources(screen=True), profile="high")
    assert "scale=960:540" in " ".join(low.args)
    assert "scale=1920:1080" in " ".join(high.args)
    assert "1200k" in " ".join(low.args)
    assert "5000k" in " ".join(high.args)


def test_lanczos_scaler_is_default_and_configurable(cfg):
    default = plan(cfg, Sources(screen=True, camera=True))
    assert "flags=lanczos" in " ".join(default.args)
    bicubic = replace(cfg, stream=replace(cfg.stream, scaler="bicubic"))
    p = build_plan(
        bicubic,
        bicubic.profiles["balanced"],
        Sources(screen=True, camera=True),
        "x264",
        live_url="rtsp://127.0.0.1:8554/live",
        hls_url="rtsp://127.0.0.1:8554/live_hls",
    )
    assert "flags=bicubic" in " ".join(p.args)
    assert "flags=lanczos" not in " ".join(p.args)


def test_bridge_copies_video_and_transcodes_aac(cfg):
    p = plan(cfg, Sources(screen=True))
    args = " ".join(p.bridge_args)
    assert "-c:v copy" in args
    assert "-c:a aac" in args
    assert "rtsp://127.0.0.1:8554/live_hls" in args
    assert "aresample=async=1" in args
