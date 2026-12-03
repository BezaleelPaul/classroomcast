"""Shared pytest fixtures. Tests never touch the real var/ directory."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402


@pytest.fixture()
def config_path(tmp_path: Path) -> Path:
    path = tmp_path / "classroomcast.toml"
    path.write_text(
        """
[server]
bind = "127.0.0.1"
http_port = 18090
https_port = 18443
hostname = "classroomcast.test"

[stream]
profile = "balanced"
encoder = "x264"

[mediamtx]
webrtc_port = 18889
api_port = 19997
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def cfg(tmp_path: Path, config_path: Path):
    config = load_config(config_path, root=tmp_path)
    config.ensure_dirs()
    return config
