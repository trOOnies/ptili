"""FastAPI application factory."""

import logging
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from ptili.backup import daily_backup, database_path
from ptili.config import PACKAGE_DIR, get_settings
from ptili.db import get_engine, session_factory
from ptili.routes import exercises, flashcards, pages, start, study
from ptili.server import WILDCARD_BINDS, fix_content_types
from ptili.web import SetupRequired, get_ctx, static_url

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
DOCS_URL = "/docs"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")  # names that only ever mean this computer
# For the refusals: the pages have a longer policy, which says the same.
NO_FRAMES = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}

logger = logging.getLogger("uvicorn.error")  # shown in the window ptili runs in

fix_content_types()


def _allowed_hosts(bound: str) -> set[str]:
    """The names ptili answers to: this computer's, the address it is served at and those of
    the ``PTILI_ALLOWED_HOSTS`` setting."""
    hosts = [*LOCAL_HOSTS, *get_settings().allowed_hosts.split(",")]
    if bound not in WILDCARD_BINDS:
        hosts.append(bound)
    return {name for host in hosts if (name := host.strip().strip("[]").lower())}


def _host_allowed(host_header: str, allowed: set[str]) -> bool:
    """DNS rebinding points another site's own name at this computer, which makes its requests
    look same-origin, so the ``Host`` header must be a name ptili answers to."""
    try:
        name = urlsplit(f"//{host_header}").hostname
    except ValueError:  # e.g. an IPv6 address cut short
        return False
    return "*" in allowed or name in allowed


def _is_cross_site(request: Request) -> bool:
    """Fetch Metadata check, with an Origin fallback for browsers that don't send it."""
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        if site in ("same-origin", "none"):
            return False
        # Cross-site GET navigations (following a link to ptili) are fine; nothing else is.
        return not (
            request.method in SAFE_METHODS
            and request.headers.get("sec-fetch-mode") == "navigate"
            and request.headers.get("sec-fetch-dest") == "document"  # and not a frame
        )
    origin = request.headers.get("origin")
    if request.method not in SAFE_METHODS and origin:
        return urlsplit(origin).netloc != request.headers.get("host")
    return False


class CachedStaticFiles(StaticFiles):
    """URLs with a content hash (?v=...) are cached for a year; others are revalidated.

    Files loaded without a hash (e.g. JS modules imported by another module) must be
    revalidated, or browsers would keep a stale copy after an update.
    """

    async def get_response(self, path: str, scope) -> Response:  # noqa: ANN001
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            versioned = b"v=" in scope.get("query_string", b"")
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable" if versioned else "no-cache"
            )
        return response


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """On closing, the copy of today goes to ``backups/``, next to the database."""
    yield
    try:
        # With no connection left, SQLite folds the -wal file into the database.
        get_engine().dispose()
        if path := database_path():
            daily_backup(path, date.today())
    except (OSError, sqlite3.Error):  # e.g. a full disk: not a reason to fail to close
        logger.exception("ptili couldn't write today's backup")


def create_app(host: str | None = None) -> FastAPI:
    """``host`` is the address ptili is served at, by default the one of the settings."""
    allowed_hosts = _allowed_hosts(get_settings().host if host is None else host)
    # The API page is served by api_docs below, so it can use the CSP nonce.
    app = FastAPI(title="ptili", docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def security(request: Request, call_next) -> Response:  # noqa: ANN001
        if not _host_allowed(request.headers.get("host", ""), allowed_hosts):
            return PlainTextResponse(
                "ptili only answers to this computer's own names (like localhost). "
                "To reach it by another name, add it to PTILI_ALLOWED_HOSTS.",
                status_code=400,
                headers=NO_FRAMES,
            )
        if _is_cross_site(request):
            return PlainTextResponse(
                "Cross-site request blocked", status_code=403, headers=NO_FRAMES
            )
        nonce = secrets.token_urlsafe(16)
        request.state.csp_nonce = nonce
        response = await call_next(request)
        csp = (
            f"script-src 'nonce-{nonce}' 'strict-dynamic'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        # Swagger UI writes HTML into the page without Trusted Types.
        if request.url.path != DOCS_URL:
            csp += "; require-trusted-types-for 'script'"
        response.headers["Content-Security-Policy"] = csp
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Vary"] = "Sec-Fetch-Dest, Sec-Fetch-Mode, Sec-Fetch-Site"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        if "text/html" not in request.headers.get("accept", ""):
            return PlainTextResponse(str(exc.detail), status_code=exc.status_code)
        with session_factory()() as session:
            ctx = get_ctx(request, session)
            return ctx.render("pages/error.html", status_code=exc.status_code, error=exc)

    @app.exception_handler(SetupRequired)
    async def setup_required(request: Request, exc: SetupRequired) -> Response:
        return RedirectResponse("/welcome", status_code=303)

    @app.get(DOCS_URL, include_in_schema=False)
    async def api_docs(request: Request) -> HTMLResponse:
        """Swagger UI for the app's routes (its JS and CSS come from a CDN)."""
        page = get_swagger_ui_html(
            openapi_url=app.openapi_url,
            title="ptili API",
            swagger_favicon_url=static_url("favicon.svg"),
        )
        nonce = request.state.csp_nonce
        return HTMLResponse(page.body.decode().replace("<script", f'<script nonce="{nonce}"'))

    app.mount("/static", CachedStaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    app.include_router(pages.setup_router)
    app.include_router(pages.router)
    app.include_router(flashcards.router)
    app.include_router(exercises.router)
    app.include_router(start.router)
    app.include_router(study.router)
    return app


app = create_app()
