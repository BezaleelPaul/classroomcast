"""PIN authentication, signed cookies and brute-force throttling."""

from __future__ import annotations

import time

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.security import AuthManager, PinStore, RateLimiter, SecretStore


def make_request(ip: str = "192.168.1.20", cookie: str | None = None, cookie_name: str = "cc_admin") -> Request:
    headers = []
    if cookie:
        headers.append((b"cookie", f"{cookie_name}={cookie}".encode()))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
            "client": (ip, 12345),
            "scheme": "http",
            "server": ("192.168.1.2", 8443),
        }
    )


def test_pin_store_creates_six_digit_pin(tmp_path):
    store = PinStore(tmp_path / "pin.txt")
    assert len(store.pin) == 6 and store.pin.isdigit()
    assert (tmp_path / "pin.txt").stat().st_mode & 0o777 == 0o600
    reloaded = PinStore(tmp_path / "pin.txt")
    assert reloaded.pin == store.pin


def test_pin_verify_and_rotate(tmp_path):
    store = PinStore(tmp_path / "pin.txt")
    assert store.verify(store.pin)
    assert not store.verify("000000" if store.pin != "000000" else "111111")
    new_pin = store.rotate()
    assert new_pin != store.pin or len(new_pin) == 6
    assert store.verify(new_pin)


def test_secret_store_is_stable(tmp_path):
    first = SecretStore(tmp_path / "secret.key")
    second = SecretStore(tmp_path / "secret.key")
    assert first.secret == second.secret
    assert len(first.secret) == 32
    assert (tmp_path / "secret.key").stat().st_mode & 0o777 == 0o600


def test_token_roundtrip_and_tampering(tmp_path):
    pins = PinStore(tmp_path / "pin.txt")
    auth = AuthManager(b"x" * 32, pins, ttl_hours=1)
    token = auth.issue_token()
    assert auth.verify_token(token)
    assert not auth.verify_token(token[:-1] + ("a" if token[-1] != "a" else "b"))
    assert not auth.verify_token("garbage")
    assert not auth.verify_token(None)


def test_expired_token_rejected(tmp_path):
    pins = PinStore(tmp_path / "pin.txt")
    auth = AuthManager(b"x" * 32, pins, ttl_hours=0)
    token = auth.issue_token()
    time.sleep(1.05)
    assert not auth.verify_token(token)


def test_login_sets_http_only_cookie(tmp_path):
    pins = PinStore(tmp_path / "pin.txt")
    auth = AuthManager(b"x" * 32, pins, ttl_hours=1)
    response = Response()
    result = auth.login(make_request(), response, pins.pin)
    assert result["ok"] is True
    cookie = response.headers["set-cookie"]
    assert "cc_admin=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    token = cookie.split("cc_admin=", 1)[1].split(";", 1)[0]
    assert auth.is_authenticated(make_request(cookie=token))


def test_wrong_pin_raises_401(tmp_path):
    pins = PinStore(tmp_path / "pin.txt")
    auth = AuthManager(b"x" * 32, pins)
    with pytest.raises(HTTPException) as exc:
        auth.login(make_request(), Response(), "not-the-pin")
    assert exc.value.status_code == 401


def test_rate_limiter_locks_after_six_failures():
    limiter = RateLimiter(attempts=6, window_seconds=300, lockout_seconds=60)
    for _ in range(6):
        assert limiter.check("192.168.1.9")[0]
        limiter.failure("192.168.1.9")
    allowed, retry = limiter.check("192.168.1.9")
    assert not allowed and retry > 0


def test_login_locks_out_after_repeated_failures(tmp_path):
    pins = PinStore(tmp_path / "pin.txt")
    auth = AuthManager(b"x" * 32, pins)
    for _ in range(6):
        with pytest.raises(HTTPException) as exc:
            auth.login(make_request("192.168.1.30"), Response(), "wrong")
        assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        auth.login(make_request("192.168.1.30"), Response(), pins.pin)
    assert exc.value.status_code == 429


def test_rotating_pin_revokes_old_tokens(tmp_path):
    pins = PinStore(tmp_path / "pin.txt")
    auth = AuthManager(b"x" * 32, pins)
    token = auth.issue_token()
    assert auth.verify_token(token)
    pins.rotate()
    assert not auth.verify_token(token)


def test_viewer_scope_cannot_control_the_class(tmp_path):
    admin_pins = PinStore(tmp_path / "pin.txt")
    viewer_pins = PinStore(tmp_path / "viewer_pin.txt")
    auth = AuthManager(b"x" * 32, admin_pins, viewer_pins=viewer_pins)

    response = Response()
    auth.login(make_request("192.168.1.40"), response, viewer_pins.pin, scope="viewer")
    cookie = response.headers["set-cookie"]
    assert "cc_viewer=" in cookie
    token = cookie.split("cc_viewer=", 1)[1].split(";", 1)[0]

    viewer_request = make_request(cookie=token, cookie_name="cc_viewer")
    assert auth.is_viewer(viewer_request)
    assert auth.viewer_authorized(viewer_request)
    assert not auth.is_authenticated(viewer_request)

    admin_scope = auth.login(make_request("192.168.1.41"), Response(), admin_pins.pin)["scope"]
    assert admin_scope == "admin"
    assert not auth.is_viewer(make_request(cookie=auth.issue_token(scope="admin"), cookie_name="cc_admin"))


def test_viewer_pin_is_checked_against_its_own_store(tmp_path):
    admin_pins = PinStore(tmp_path / "pin.txt")
    viewer_pins = PinStore(tmp_path / "viewer_pin.txt")
    auth = AuthManager(b"x" * 32, admin_pins, viewer_pins=viewer_pins)
    with pytest.raises(HTTPException) as exc:
        auth.login(make_request("192.168.1.42"), Response(), admin_pins.pin, scope="viewer")
    assert exc.value.status_code == 401
