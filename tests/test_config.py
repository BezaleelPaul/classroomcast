"""Configuration validation and defaults."""

from __future__ import annotations

import pytest

from app.config import ConfigError, DEFAULT_PROFILES, load_config


def test_defaults_are_offline_and_private(cfg):
    assert cfg.server.http_port == 18090
    assert cfg.server.hostname == "classroomcast.test"
    assert "127.0.0.0/8" in cfg.server.allowed_networks
    assert cfg.mediamtx.live_path == "live"
    assert cfg.mediamtx.hls_path == "live_hls"
    assert cfg.stream.engine == "ffmpeg"
    assert cfg.stream.composition == "pip"
    assert cfg.stream.scaler == "lanczos"
    assert cfg.stream.source_max_kbps == 6000


def test_profiles_match_requirements(cfg):
    low = cfg.profiles["low"]
    balanced = cfg.profiles["balanced"]
    high = cfg.profiles["high"]
    assert (low.width, low.height, low.fps) == (960, 540, 25)
    assert (balanced.width, balanced.height, balanced.fps) == (1280, 720, 30)
    assert (high.width, high.height, high.fps) == (1920, 1080, 30)
    assert 1000 <= low.bitrate_kbps <= 1500
    assert 2000 <= balanced.bitrate_kbps <= 3500
    assert 4000 <= high.bitrate_kbps <= 6000


def test_invalid_scaler_rejected(tmp_path, config_path):
    text = config_path.read_text().replace('encoder = "x264"', 'encoder = "x264"\nscaler = "nearest"')
    path = tmp_path / "scaler.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match="stream.scaler"):
        load_config(path, root=tmp_path)


def test_unknown_profile_rejected(tmp_path, config_path):
    text = config_path.read_text().replace('profile = "balanced"', 'profile = "cinema"')
    path = tmp_path / "bad.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match="stream.profile"):
        load_config(path, root=tmp_path)


def test_port_collision_rejected(tmp_path, config_path):
    text = config_path.read_text().replace("https_port = 18443", "https_port = 8888")
    path = tmp_path / "clash.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match="collide"):
        load_config(path, root=tmp_path)


def test_allowed_networks_are_normalised(tmp_path, config_path):
    text = config_path.read_text().replace(
        'bind = "127.0.0.1"',
        'bind = "127.0.0.1"\nallowed_networks = ["192.168.1.0/24", "10.0.0.0/8"]',
    )
    path = tmp_path / "nets.toml"
    path.write_text(text)
    config = load_config(path, root=tmp_path)
    assert config.server.allowed_networks == ("192.168.1.0/24", "10.0.0.0/8")


def test_public_urls_use_expected_ports(cfg):
    urls = cfg.public_urls("192.168.1.50")
    assert urls["teacher"] == "https://192.168.1.50:18443/teacher"
    assert urls["viewer"] == "http://192.168.1.50:18090/tv"
    assert urls["hls"].endswith("/live_hls/index.m3u8")


def test_profiles_can_be_overridden(tmp_path, config_path):
    text = config_path.read_text() + '\n[profiles.low]\nfps = 20\n'
    path = tmp_path / "profiles.toml"
    path.write_text(text)
    config = load_config(path, root=tmp_path)
    assert config.profiles["low"].fps == 20
    assert config.profiles["low"].height == DEFAULT_PROFILES["low"].height
