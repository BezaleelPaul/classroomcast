"""Run ClassroomCast on two ports from one event loop.

``8090`` serves the TV viewer over plain HTTP because smart-TV browsers often
reject self-signed certificates. ``8443`` serves the teacher portal and
dashboard over HTTPS because screen capture requires a secure context.
Both servers share one FastAPI app and one supervisor.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sys

import uvicorn

from .config import load_config
from .main import create_app
from .supervisor import Supervisor


class _QuietServer(uvicorn.Server):
    """Two servers cannot both own process signals."""

    @contextlib.contextmanager
    def capture_signals(self):  # type: ignore[override]
        yield


async def _run() -> int:
    cfg = load_config()
    cfg.ensure_dirs()
    supervisor = Supervisor(cfg)
    await supervisor.start()
    app = create_app(cfg, supervisor=supervisor, start_supervisor=False)

    certs = cfg.paths.certs
    https = _QuietServer(
        uvicorn.Config(
            app,
            host=cfg.server.bind,
            port=cfg.server.https_port,
            lifespan="off",
            log_level="info",
            access_log=False,
            proxy_headers=False,
            ssl_certfile=str(certs / "server-chain.crt"),
            ssl_keyfile=str(certs / "server.key"),
        )
    )
    http = _QuietServer(
        uvicorn.Config(
            app,
            host=cfg.server.bind,
            port=cfg.server.http_port,
            lifespan="off",
            log_level="warning",
            access_log=False,
            proxy_headers=False,
        )
    )

    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()

    def request_stop() -> None:
        https.should_exit = True
        http.should_exit = True
        stopping.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, request_stop)

    print(
        f"ClassroomCast: teacher https://{cfg.server.hostname}:{cfg.server.https_port}/teacher"
        f"  |  TV http://{supervisor.lan_ip}:{cfg.server.http_port}/tv",
        flush=True,
    )
    tasks = [asyncio.create_task(https.serve()), asyncio.create_task(http.serve())]
    try:
        await stopping.wait()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        client = getattr(app.state, "httpx", None)
        if client is not None and not client.is_closed:
            await client.aclose()
        await supervisor.stop()
    return 0


def main() -> int:
    try:
        return asyncio.run(_run())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
