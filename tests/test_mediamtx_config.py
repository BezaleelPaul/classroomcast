"""Generated MediaMTX configuration: security, ICE hosts, paths."""

from __future__ import annotations

from pathlib import Path

from app.config import load_config
from app.mediamtx import _ice_hosts, ensure_publish_password, render_config


def test_ice_hosts_never_advertise_docker_or_tailscale():
    hosts = _ice_hosts("192.168.1.7")
    assert hosts == ["192.168.1.7", "127.0.0.1"]
    assert all(not h.startswith("172.") for h in hosts)
    assert _ice_hosts("127.0.0.1") == ["127.0.0.1"]


def test_rendered_config_is_locked_down(cfg):
    text = render_config(
        cfg,
        lan_ip="192.168.1.7",
        camera_source="",
        publish_password="secret-pw",
    )
    assert "apiAddress: 127.0.0.1:" in text
    assert "webrtcAddress: 127.0.0.1:" in text
    assert "webrtcIPsFromInterfaces: no" in text
    assert 'webrtcAdditionalHosts: ["192.168.1.7", "127.0.0.1"]' in text
    assert "playback: no" in text
    assert "pprof: no" in text
    assert "moq: no" in text
    assert "srt: yes" in text
    assert "hlsVariant: mpegts" in text
    assert "secret-pw" in text
    # Publish is restricted to the camera path for the phone credential.
    assert 'path: "~^camera$"' in text


def test_pull_source_is_rendered(cfg):
    text = render_config(
        cfg,
        lan_ip="192.168.43.1",
        camera_source="rtsp://192.168.43.22:8080/video",
        publish_password="pw",
    )
    assert "source: \"rtsp://192.168.43.22:8080/video\"" in text
    assert "sourceProtocol: \"tcp\"" in text


def test_all_paths_are_declared(cfg):
    text = render_config(cfg, lan_ip="192.168.1.7", camera_source="", publish_password="pw")
    for path in ("camera", "teacher_screen", "teacher_cam", "live", "live_hls"):
        assert f"  {path}:" in text


def test_publish_password_is_persistent(cfg):
    first = ensure_publish_password(cfg)
    second = ensure_publish_password(cfg)
    assert first == second
    assert (cfg.paths.var / "camera_password.txt").stat().st_mode & 0o777 == 0o600


def test_config_uses_private_lan_only(tmp_path: Path):
    config = load_config(root=tmp_path)
    text = render_config(config, lan_ip="10.0.0.5", camera_source="", publish_password="pw")
    # The LAN subnet itself is added even if the config only lists RFC1918 ranges.
    assert "10.0.0.0/8" in text
