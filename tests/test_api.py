"""API surface: auth gate, LAN guard, viewer config and security headers."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.supervisor import Supervisor


@pytest.fixture()
def app(cfg):
    supervisor = Supervisor(cfg)
    return create_app(cfg, supervisor=supervisor, start_supervisor=False)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


def login(client: TestClient, app) -> None:
    pin = app.state.supervisor.pins.pin
    response = client.post("/api/login", json={"pin": pin})
    assert response.status_code == 200, response.text


def test_health_and_public_are_open(client):
    assert client.get("/healthz").json() == {"ok": True}
    info = client.get("/api/public").json()
    assert info["name"] == "ClassroomCast"
    assert info["state"] == "idle"


def test_control_requires_login(client):
    assert client.get("/api/status").status_code == 401
    assert client.post("/api/session/start").status_code == 401
    assert client.post("/whip", content=b"v=0").status_code == 401


def test_login_rejects_wrong_pin(client):
    response = client.post("/api/login", json={"pin": "000000"})
    assert response.status_code == 401
    assert response.json()["ok"] is False


def test_login_and_status(client, app):
    login(client, app)
    response = client.get("/api/status")
    assert response.status_code == 200
    data = response.json()
    assert data["state"] == "idle"
    assert data["settings"]["profile"] == "balanced"
    assert data["camera_ingest"]["rtsp_url"].startswith("rtsp://")
    assert data["camera_ingest"]["srt_url"].startswith("srt://")
    assert data["urls"]["viewer"].endswith("/tv")


def test_profile_and_composition_validation(client, app):
    login(client, app)
    assert client.post("/api/profile", json={"profile": "high"}).status_code == 200
    assert client.post("/api/profile", json={"profile": "imax"}).status_code == 422
    assert client.post("/api/composition", json={"mode": "camera"}).json()["composition"] == "camera"
    assert client.post("/api/composition", json={"mode": "nope"}).status_code == 400


def test_viewer_config_and_pin_gate(client, app):
    data = client.get("/api/viewer/config").json()
    assert data["authorized"] is True
    assert data["hls"].startswith("http://")

    login(client, app)
    client.post("/api/viewer-pin", json={"enabled": True})
    client.post("/api/logout")

    locked = client.get("/api/viewer/config").json()
    assert locked["authorized"] is False
    assert locked["requires_pin"] is True
    assert client.post("/api/viewer/heartbeat", json={"id": "tv-1", "mode": "hls"}).status_code == 401

    viewer_pin = app.state.supervisor.viewer_pins.pin
    response = client.post("/api/login", json={"pin": viewer_pin, "scope": "viewer"})
    assert response.status_code == 200
    assert client.get("/api/viewer/config").json()["authorized"] is True
    # A TV token must not unlock the dashboard.
    assert client.get("/api/status").status_code == 401


def test_heartbeat_requires_id(client, app):
    login(client, app)
    response = client.post("/api/viewer/heartbeat", json={"id": "", "mode": "webrtc"})
    assert response.status_code == 422 or response.json().get("ok") is False


def test_security_headers_present(client):
    response = client.get("/")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]


def test_non_private_client_is_blocked(app):
    with TestClient(app, client=("8.8.8.8", 4444)) as outside:
        response = outside.get("/")
        assert response.status_code == 403
        assert "classroom network" in response.text


def test_logs_only_allow_known_files(client, app):
    login(client, app)
    assert client.get("/api/logs/classroomcast.log").status_code == 200
    assert client.get("/api/logs/../../etc/passwd").status_code in (400, 404)
