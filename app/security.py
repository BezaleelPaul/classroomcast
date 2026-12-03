"""Local PIN authentication and signed-cookie sessions.

There is no cloud identity, no external auth service and no telemetry. The PIN
is a classroom pairing code, not a replacement for operating-system security.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from .util import atomic_write, iso_now

COOKIE_NAME = "cc_admin"
VIEWER_COOKIE_NAME = "cc_viewer"
SCOPES = {"admin", "viewer"}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


class PinStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._pin = self._load_or_create()

    def _load_or_create(self) -> str:
        if self.path.exists():
            pin = self.path.read_text().strip()
            if pin.isdigit() and 4 <= len(pin) <= 8:
                return pin
        pin = f"{secrets.randbelow(900000) + 100000:06d}"
        atomic_write(self.path, pin + "\n", mode=0o600)
        return pin

    @property
    def pin(self) -> str:
        return self._pin

    def verify(self, candidate: str) -> bool:
        return hmac.compare_digest(self.pin, (candidate or "").strip())

    def rotate(self) -> str:
        with self._lock:
            pin = f"{secrets.randbelow(900000) + 100000:06d}"
            self._pin = pin
            atomic_write(self.path, pin + "\n", mode=0o600)
            return pin


class SecretStore:
    def __init__(self, path: Path):
        self.path = path
        if path.exists():
            self._secret = path.read_bytes()
        else:
            self._secret = secrets.token_bytes(32)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self._secret)
            path.chmod(0o600)

    @property
    def secret(self) -> bytes:
        return self._secret


class RateLimiter:
    """Tiny in-memory limiter for the PIN endpoint."""

    def __init__(self, attempts: int = 6, window_seconds: int = 300, lockout_seconds: int = 300):
        self.attempts = attempts
        self.window = window_seconds
        self.lockout = lockout_seconds
        self._hits: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            until = self._locked.get(key)
            if until and until > now:
                return False, int(until - now)
            if until and until <= now:
                self._locked.pop(key, None)
                self._hits.pop(key, None)
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            self._hits[key] = hits
            return True, 0

    def failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            hits.append(now)
            self._hits[key] = hits
            if len(hits) >= self.attempts:
                self._locked[key] = now + self.lockout
                self._hits[key] = []

    def success(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
            self._locked.pop(key, None)


class AuthManager:
    def __init__(
        self,
        secret: bytes,
        pins: PinStore,
        ttl_hours: int = 12,
        viewer_pins: PinStore | None = None,
    ):
        self.secret = secret
        self.pins = pins
        self.viewer_pins = viewer_pins
        self.ttl_seconds = ttl_hours * 3600
        self.limiter = RateLimiter()

    def _pin_stamp(self, store: PinStore) -> str:
        return hmac.new(self.secret, store.pin.encode(), hashlib.sha256).hexdigest()[:24]

    def issue_token(self, subject: str = "operator", scope: str = "admin") -> str:
        scope = scope if scope in SCOPES else "admin"
        store = self.viewer_pins if scope == "viewer" and self.viewer_pins else self.pins
        payload = {
            "sub": subject,
            "scope": scope,
            "pv": self._pin_stamp(store),
            "exp": int(time.time()) + self.ttl_seconds,
            "iat": int(time.time()),
        }
        body = _b64(json.dumps(payload, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def _token_scope(self, token: str | None) -> str | None:
        if not token or "." not in token:
            return None
        body, sig = token.rsplit(".", 1)
        expected = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            payload = json.loads(_unb64(body))
        except (ValueError, json.JSONDecodeError):
            return None
        if int(payload.get("exp", 0)) <= time.time():
            return None
        scope = str(payload.get("scope") or "admin")
        if scope not in SCOPES:
            return None
        store = self.viewer_pins if scope == "viewer" and self.viewer_pins else self.pins
        # Rotating a PIN revokes every token issued under the old PIN.
        if str(payload.get("pv") or "") != self._pin_stamp(store):
            return None
        return scope

    def verify_token(self, token: str | None, scope: str | None = None) -> bool:
        actual = self._token_scope(token)
        if actual is None:
            return False
        return scope is None or actual == scope

    def login(
        self,
        request: Request,
        response: Response,
        pin: str,
        scope: str = "admin",
    ) -> dict[str, Any]:
        scope = scope if scope in SCOPES else "admin"
        key = f"{client_ip(request)}:{scope}"
        allowed, retry = self.limiter.check(key)
        if not allowed:
            raise HTTPException(status_code=429, detail=f"Too many attempts. Retry in {retry}s.")
        pins = self.viewer_pins if scope == "viewer" and self.viewer_pins else self.pins
        if not pins.verify(pin):
            self.limiter.failure(key)
            raise HTTPException(status_code=401, detail="Incorrect session PIN")
        self.limiter.success(key)
        token = self.issue_token(scope=scope)
        secure = request.url.scheme == "https"
        response.set_cookie(
            COOKIE_NAME if scope == "admin" else VIEWER_COOKIE_NAME,
            token,
            max_age=self.ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )
        return {"ok": True, "expires_in": self.ttl_seconds, "scope": scope}

    def logout(self, response: Response) -> None:
        response.delete_cookie(COOKIE_NAME, path="/")
        response.delete_cookie(VIEWER_COOKIE_NAME, path="/")

    def is_authenticated(self, request: Request) -> bool:
        """Admin/teacher session only. Use viewer_authorized for TVs."""
        return self.verify_token(request.cookies.get(COOKIE_NAME), scope="admin")

    def is_viewer(self, request: Request) -> bool:
        return self.verify_token(request.cookies.get(VIEWER_COOKIE_NAME), scope="viewer")

    def viewer_authorized(self, request: Request) -> bool:
        return self.is_authenticated(request) or self.is_viewer(request)

    def require(self, request: Request) -> None:
        if not self.is_authenticated(request):
            raise HTTPException(status_code=401, detail="Dashboard login required")


def client_ip(request: Request) -> str:
    # Do not trust X-Forwarded-For: services are bound directly to the LAN.
    return request.client.host if request.client else "unknown"


def set_security_headers(response: Response, *, hls_port: int = 8888) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; media-src 'self' blob: "
        f"http://*:{hls_port}; connect-src 'self' http://*:{hls_port} ws://*:*; "
        "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
        "font-src 'self'; frame-ancestors 'self'",
    )


def pin_display_hint(pin: str) -> str:
    return f"Session PIN: {pin} (written to var/pin.txt, mode 0600) at {iso_now()}"
