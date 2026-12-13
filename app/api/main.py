"""The FastAPI app: routers, the localhost guard, and readable errors (R8)."""

from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import (
    artefacts,
    change,
    chat,
    code,
    deployment,
    design,
    drift,
    projects,
    requirements,
    tests,
    trace,
    voice,
)
from app.api.routes import run as run_routes
from app.api.routes import sessions as session_routes
from app.api.routes import tickets as ticket_routes
from app.core.jobs import JobBusyError, readable_error
from app.core.phases import PhaseError
from app.core.workspace import PROPOSALS_DIR, WorkspaceError
from app.services import run as run_service

# The SDK logs its own error text and stack trace; the UI shows our clear messages instead.
logging.getLogger("openai.agents").setLevel(logging.CRITICAL)

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
HOST = "127.0.0.1"
PORT = int(os.environ.get("SE_ENV_PORT", "8000"))


def _hostname(value: str) -> str | None:
    """The host name of a Host header ("localhost:8000") or an Origin ("http://…")."""
    try:
        parts = urlsplit(value if "://" in value else f"//{value}")
        return parts.hostname
    except ValueError:
        return None


class LocalOnly:
    """Only this machine's browser may drive the API.

    - The Host header must be a local name, so a web page can't reach the API through a
      name it controls that points to 127.0.0.1 (DNS rebinding).
    - An Origin header, which browsers send with every cross-site request and with every
      POST, must be the environment's own page (the same host and port) or Vite's dev
      server, so another site the developer has open can't send it actions. Not any local
      page: since step 26 the generated software runs on 127.0.0.1 too, and its pages
      must not be able to drive the environment.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host, origin = headers.get("host", ""), headers.get("origin")
        if _hostname(host) not in LOCAL_HOSTS or (
            origin is not None and not _own_origin(origin, host)
        ):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            body = json.dumps({"message": "Only this computer can use the environment."})
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": body.encode()})
            return
        await self.app(scope, receive, send)


FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class SinglePageApp(StaticFiles):
    """The built React UI (step 24). A path that isn't a file is a page of the app (e.g.
    /projects/library/code): index.html answers, and the app's router shows it. Unknown
    /api paths stay 404s."""

    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
            page = path in ("", ".", "index.html")
        except StarletteHTTPException as error:
            if error.status_code != 404 or path.startswith("api"):
                raise
            response, page = await super().get_response("index.html", scope), True
        if page:
            # The page names the built scripts, which change with each build: asked again
            # each time (found in the end-to-end check: after a rebuild the browser kept
            # the old page, and with it the old UI). The scripts' names carry a hash.
            response.headers["Cache-Control"] = "no-cache"
        return response


# Vite's dev server (npm run dev) proxies /api here; more with SE_ENV_DEV_ORIGINS.
DEV_ORIGINS = frozenset(
    {"http://127.0.0.1:5173", "http://localhost:5173"}
    | {o.strip() for o in os.environ.get("SE_ENV_DEV_ORIGINS", "").split(",") if o.strip()}
)


def _own_origin(origin: str, host: str) -> bool:
    """The page is the environment's own (same host and port), or Vite's dev server."""
    return origin.rstrip("/") in DEV_ORIGINS or origin.rstrip("/") == f"http://{host}"


def _error(status: int, message: str, retryable: bool = False) -> JSONResponse:
    return JSONResponse({"detail": {"message": message, "retryable": retryable}}, status)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs left behind by a killed environment are removed at the start; every run stops
    when the environment closes (step 26). SE_ENV_RUN_CLEANUP=0 skips it (tests)."""
    cleanup = os.environ.get("SE_ENV_RUN_CLEANUP", "1") != "0"
    if cleanup:
        run_service.begin_removing_leftovers()
        threading.Thread(target=run_service.remove_leftovers, daemon=True).start()
    yield
    if cleanup:
        run_service.stop_all()


def create_app() -> FastAPI:
    app = FastAPI(
        lifespan=lifespan,
        title="Atelier",
        description="The API of Atelier, the AI-assisted software engineering environment.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    @app.exception_handler(WorkspaceError)
    async def workspace_error(request: Request, error: WorkspaceError) -> JSONResponse:
        return _error(400, str(error))

    @app.exception_handler(PhaseError)
    async def phase_error(request: Request, error: PhaseError) -> JSONResponse:
        return _error(409, str(error))

    @app.exception_handler(FileNotFoundError)
    async def gone(request: Request, error: FileNotFoundError) -> JSONResponse:
        """A proposal accepted or discarded while a request read it (found by the
        end-to-end tests, step 31: the UI asks about a proposal while Accept removes it)."""
        if f"/{PROPOSALS_DIR}/" in str(error.filename or ""):
            return _error(404, "This proposal doesn't exist anymore (accepted or discarded).")
        return _error(500, "A file the environment needs is missing. Please try again.")

    @app.exception_handler(JobBusyError)
    async def busy_error(request: Request, error: JobBusyError) -> JSONResponse:
        return _error(409, str(error), retryable=True)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, error: Exception) -> JSONResponse:
        """Any other error answers in our format too, so the UI shows what happened instead
        of "Unexpected token 'I'" from a plain-text "Internal Server Error" (review of
        2026-12-13, M3). The traceback goes to the log."""
        logging.getLogger("app.api").exception("Unexpected error in %s", request.url.path)
        return _error(500, readable_error(error), retryable=True)

    for module in (
        projects,
        chat,
        artefacts,
        requirements,
        design,
        code,
        tests,
        deployment,
        drift,
        change,
        trace,
        voice,
        run_routes,
        session_routes,
        ticket_routes,
    ):
        app.include_router(module.router, prefix="/api")
    if (FRONTEND / "index.html").is_file():
        app.mount("/", SinglePageApp(directory=FRONTEND, html=True), name="ui")
    app.add_middleware(LocalOnly)
    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
