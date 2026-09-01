"""
ClassSync backend entry point.

Security posture: this API holds Google-delegated authority over the student's
mailbox and calendar and has no authentication of its own. It therefore binds to
loopback only, and CORS is restricted to an explicit origin list. Do not expose
it on 0.0.0.0 without putting an authenticating proxy in front of it — see
``CLASSSYNC_HOST`` in config.py.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from backend.config import (
    ALLOWED_ORIGINS,
    SERVER_HOST,
    SERVER_PORT,
    WEB_DIR,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: Starlette):
    """Own the poller's lifecycle so it cannot outlive the process."""
    from backend.services import poller

    logger.info("ClassSync backend listening on http://%s:%s", SERVER_HOST, SERVER_PORT)
    if WEB_DIR.exists():
        logger.info("Serving web UI from %s", WEB_DIR)
    try:
        yield
    finally:
        if poller.is_running():
            poller.stop_polling()
        logger.info("ClassSync backend stopped")


async def index(request):
    """Serve the web UI shell."""
    index_file = WEB_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return JSONResponse(
        {"error": "web_ui_missing", "detail": f"No index.html under {WEB_DIR}"},
        status_code=404,
    )


def create_app() -> Starlette:
    from backend.api.routes import routes as api_routes

    routes = [*api_routes, Route("/", index, methods=["GET"])]

    # Static assets are mounted last so they cannot shadow an API route.
    if WEB_DIR.exists():
        routes.append(Mount("/", app=StaticFiles(directory=str(WEB_DIR), html=True)))

    app = Starlette(routes=routes, lifespan=lifespan)

    # Explicit origins, not "*". Credentialed wildcard CORS is invalid per spec
    # and would be reckless for an API with mailbox access.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    return app


app = create_app()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    # Quiet the noisiest third-party loggers so agent decisions stay readable.
    for noisy in ("googleapiclient.discovery_cache", "urllib3", "botocore", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    import uvicorn

    # reload=False deliberately: the reloader forks a child process, which
    # discards module-level state such as the scheduler and the pending OAuth
    # flow, and leaves orphaned processes behind.
    uvicorn.run(
        app,
        host=SERVER_HOST,
        port=SERVER_PORT,
        log_level="info",
        access_log=False,
    )


if __name__ == "__main__":
    main()
