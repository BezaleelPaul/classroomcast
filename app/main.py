"""FastAPI application: pages, local API and same-origin WebRTC proxies."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .config import Config, load_config
from .models import (
    AudioSourceRequest,
    CameraSourceRequest,
    CameraTestRequest,
    CertRegenerateRequest,
    LoginRequest,
    ProfileRequest,
    ViewerEvent,
    ViewerHeartbeat,
)
from .security import client_ip, set_security_headers
from .supervisor import Supervisor
from .util import ip_in_networks

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
STATIC_DIR = WEB_DIR / "static"


def _supervisor(request: Request) -> Supervisor:
    sup = getattr(request.app.state, "supervisor", None)
    if sup is None:
        raise HTTPException(status_code=503, detail="controller is starting")
    return sup


def require_auth(request: Request) -> Supervisor:
    sup = _supervisor(request)
    if not sup.auth.is_authenticated(request):
        raise HTTPException(status_code=401, detail="login required")
    return sup


def _page(name: str, *, no_store: bool = False) -> FileResponse:
    headers = {"Cache-Control": "no-store"} if no_store else {}
    return FileResponse(WEB_DIR / name, headers=headers)


def create_app(
    cfg: Config | None = None,
    supervisor: Supervisor | None = None,
    *,
    start_supervisor: bool = True,
) -> FastAPI:
    cfg = cfg or load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        owned = False
        sup = app.state.supervisor
        if sup is None:
            sup = Supervisor(app.state.cfg)
            app.state.supervisor = sup
            owned = True
        if getattr(app.state, "httpx", None) is None:
            app.state.httpx = httpx.AsyncClient(timeout=8.0)
        if start_supervisor:
            await sup.start()
        try:
            yield
        finally:
            if start_supervisor and owned:
                await sup.stop()
            client = getattr(app.state, "httpx", None)
            if client is not None and not client.is_closed:
                await client.aclose()

    app = FastAPI(
        title="ClassroomCast",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.cfg = cfg
    app.state.supervisor = supervisor
    app.state.httpx = httpx.AsyncClient(timeout=8.0)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        ip = client_ip(request)
        if ip not in {"127.0.0.1", "::1", "testclient"}:
            if not ip_in_networks(ip, cfg.server.allowed_networks):
                return PlainTextResponse(
                    "ClassroomCast is only reachable from the classroom network.",
                    status_code=403,
                )
        response = await call_next(request)
        set_security_headers(response, hls_port=cfg.mediamtx.hls_port)
        return response

    # ------------------------------------------------------------------ pages
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return _page("index.html")

    @app.get("/teacher", include_in_schema=False)
    async def teacher_page() -> FileResponse:
        return _page("teacher.html", no_store=True)

    @app.get("/dashboard", include_in_schema=False)
    async def dashboard_page() -> FileResponse:
        return _page("dashboard.html", no_store=True)

    @app.get("/tv", include_in_schema=False)
    async def tv_page() -> FileResponse:
        return _page("tv.html", no_store=True)

    @app.get("/login", include_in_schema=False)
    async def login_page() -> FileResponse:
        return _page("login.html", no_store=True)

    @app.get("/ca.crt", include_in_schema=False)
    async def ca_cert(request: Request) -> FileResponse:
        sup = _supervisor(request)
        path = sup.cfg.paths.certs / "ca.crt"
        if not path.exists():
            raise HTTPException(status_code=404, detail="CA not generated yet")
        return FileResponse(path, media_type="application/x-x509-ca-cert", filename="classroomcast-ca.crt")

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, Any]:
        return {"ok": True}

    # ------------------------------------------------------------------ auth
    @app.post("/api/login")
    async def login(request: Request, response: Response, body: LoginRequest) -> dict[str, Any]:
        sup = _supervisor(request)
        return sup.auth.login(request, response, body.pin, scope=body.scope)

    @app.post("/api/logout")
    async def logout(request: Request, response: Response) -> dict[str, Any]:
        sup = _supervisor(request)
        sup.auth.logout(response)
        return {"ok": True}

    @app.get("/api/session")
    async def session_state(request: Request) -> dict[str, Any]:
        sup = _supervisor(request)
        return {
            "authenticated": sup.auth.is_authenticated(request),
            "state": sup.state,
            "viewer_requires_pin": sup.viewer_requires_pin,
        }

    @app.get("/api/public")
    async def public_info(request: Request) -> dict[str, Any]:
        sup = _supervisor(request)
        return {
            "name": "ClassroomCast",
            "hostname": sup.cfg.server.hostname,
            "state": sup.state,
            "viewer_requires_pin": sup.viewer_requires_pin,
            "version": "1.0.0",
        }

    # ------------------------------------------------------------------ control
    @app.get("/api/status")
    async def status(request: Request, sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return sup.snapshot()

    @app.post("/api/session/start")
    async def start_session(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return await sup.start_session()

    @app.post("/api/session/stop")
    async def stop_session(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return await sup.stop_session()

    @app.post("/api/session/restart")
    async def restart_session(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return await sup.restart_pipeline()

    @app.post("/api/profile")
    async def set_profile(
        body: ProfileRequest, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return sup.set_profile(body.profile)

    @app.post("/api/auto-quality")
    async def set_auto_quality(
        body: dict[str, Any], sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return sup.set_auto_quality(bool(body.get("enabled")))

    @app.post("/api/camera/source")
    async def set_camera_source(
        body: CameraSourceRequest, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return sup.set_camera_source(body.source)

    @app.post("/api/camera/test")
    async def test_camera(
        body: CameraTestRequest, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return await sup.test_camera_source(body.source)

    @app.post("/api/composition")
    async def set_composition(
        body: dict[str, Any], sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            return sup.set_composition(str(body.get("mode", "")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/audio")
    async def set_audio(
        body: AudioSourceRequest, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            return sup.set_audio_source(body.source)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/engine")
    async def set_engine(
        body: dict[str, Any], sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            return sup.set_engine(str(body.get("engine", "")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/viewer-pin")
    async def set_viewer_pin(
        body: dict[str, Any], sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return sup.set_viewer_pin(bool(body.get("enabled")))

    @app.post("/api/pin/rotate")
    async def rotate_pin(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return sup.rotate_pin()

    @app.post("/api/certs/regenerate")
    async def regenerate_certs(
        body: CertRegenerateRequest | None = None, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return await sup.regenerate_certs()

    @app.get("/api/events")
    async def events(
        limit: int = 100, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return {"events": sup.db.recent_events(max(1, min(limit, 500)))}

    @app.get("/api/diagnostics")
    async def diagnostics(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return sup.diagnostics()

    @app.get("/api/logs/{name}")
    async def logs(
        name: str, lines: int = 120, sup: Supervisor = Depends(require_auth)
    ) -> dict[str, Any]:
        return sup.logs(name, lines)

    @app.get("/api/camera/credentials")
    async def camera_credentials(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return sup.camera_credentials()

    @app.get("/api/pin")
    async def current_pin(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return {"pin": sup.pins.pin}

    @app.get("/api/viewer-pin")
    async def current_viewer_pin(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return {"pin": sup.viewer_pins.pin, "required": sup.viewer_requires_pin}

    @app.post("/api/viewer-pin/rotate")
    async def rotate_viewer_pin(sup: Supervisor = Depends(require_auth)) -> dict[str, Any]:
        return sup.rotate_viewer_pin()

    # ------------------------------------------------------------------ viewers
    @app.get("/api/viewer/config")
    async def viewer_config(request: Request) -> dict[str, Any]:
        sup = _supervisor(request)
        authorized = (not sup.viewer_requires_pin) or sup.auth.viewer_authorized(request)
        if not authorized:
            return {
                "authorized": False,
                "requires_pin": True,
                "state": sup.state,
                "hostname": sup.cfg.server.hostname,
            }
        return {
            "authorized": True,
            "requires_pin": sup.viewer_requires_pin,
            "state": sup.state,
            "live_ready": bool(sup.source_state()["live"]["ready"]),
            "hostname": sup.cfg.server.hostname,
            "ip": sup.lan_ip,
            "whep": "/whep",
            "hls": (
                f"http://{sup.lan_ip}:{sup.cfg.mediamtx.hls_port}/"
                f"{sup.cfg.mediamtx.hls_path}/index.m3u8"
            ),
            "profile": sup.effective_profile,
            "session_uptime": (
                round(time.monotonic() - sup.session_started_at, 0)
                if sup.session_started_at
                else 0
            ),
        }

    @app.post("/api/viewer/heartbeat")
    async def viewer_heartbeat(request: Request, body: ViewerHeartbeat) -> dict[str, Any]:
        sup = _supervisor(request)
        if sup.viewer_requires_pin and not sup.auth.viewer_authorized(request):
            raise HTTPException(status_code=401, detail="viewer PIN required")
        return sup.touch_viewer(body.model_dump(), client_ip(request))

    @app.post("/api/viewer/event")
    async def viewer_event(request: Request, body: ViewerEvent) -> dict[str, Any]:
        sup = _supervisor(request)
        if sup.viewer_requires_pin and not sup.auth.viewer_authorized(request):
            raise HTTPException(status_code=401, detail="viewer PIN required")
        sup.viewer_event(body.model_dump())
        return {"ok": True}

    # ------------------------------------------------------------------ WebRTC
    def _webrtc_base(sup: Supervisor) -> str:
        return f"http://127.0.0.1:{sup.cfg.mediamtx.webrtc_port}"

    async def _proxy_sdp(
        request: Request, sup: Supervisor, *, kind: str, path: str, session: str | None = None
    ) -> Response:
        client: httpx.AsyncClient = request.app.state.httpx
        base = _webrtc_base(sup)
        url = f"{base}/{path}/{kind}"
        if session:
            url += f"/{session}"
        try:
            if request.method == "DELETE":
                upstream = await client.delete(url)
            else:
                body = await request.body()
                upstream = await client.post(
                    url,
                    content=body,
                    headers={"Content-Type": request.headers.get("content-type", "application/sdp")},
                )
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"MediaMTX WebRTC unreachable: {exc}") from exc
        headers: dict[str, str] = {}
        location = upstream.headers.get("Location")
        if location:
            tail = location.rsplit("/", 1)[-1]
            headers["Location"] = f"/{kind}/{tail}"
        if upstream.status_code >= 400:
            return Response(
                content=upstream.content,
                status_code=upstream.status_code,
                media_type=upstream.headers.get("content-type", "text/plain"),
                headers=headers,
            )
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type="application/sdp",
            headers=headers,
        )

    @app.post("/whep")
    async def whep(request: Request, sup: Supervisor = Depends(_supervisor)) -> Response:
        if sup.viewer_requires_pin and not sup.auth.viewer_authorized(request):
            raise HTTPException(status_code=401, detail="viewer PIN required")
        return await _proxy_sdp(request, sup, kind="whep", path=sup.cfg.mediamtx.live_path)

    @app.delete("/whep/{session}")
    async def whep_delete(
        session: str, request: Request, sup: Supervisor = Depends(_supervisor)
    ) -> Response:
        return await _proxy_sdp(
            request, sup, kind="whep", path=sup.cfg.mediamtx.live_path, session=session
        )

    @app.post("/whip")
    async def whip(request: Request, sup: Supervisor = Depends(require_auth)) -> Response:
        return await _proxy_sdp(
            request, sup, kind="whip", path=sup.cfg.mediamtx.screen_path
        )

    @app.delete("/whip/{session}")
    async def whip_delete(
        session: str, request: Request, sup: Supervisor = Depends(require_auth)
    ) -> Response:
        return await _proxy_sdp(
            request, sup, kind="whip", path=sup.cfg.mediamtx.screen_path, session=session
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"ok": False, "error": exc.detail, "status": exc.status_code},
        )

    return app
