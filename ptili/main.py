"""FastAPI application factory."""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from ptili.config import PACKAGE_DIR, get_settings
from ptili.daily_backup import back_up_on_closing, back_up_on_starting
from ptili.db import get_engine, session_factory
from ptili.routes import exercises, flashcards, pages, start, study
from ptili.security import allowed_hosts, keep_other_sites_out
from ptili.server import fix_content_types
from ptili.web import SetupRequired, get_ctx, static_url

DOCS_URL = "/docs"

fix_content_types()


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
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = get_engine()
    database = Path(engine.url.database or "")
    back_up_on_starting(database)
    yield
    engine.dispose()  # close the database connections on the way out
    back_up_on_closing(database)


def create_app(host: str | None = None) -> FastAPI:
    """``host`` is the address ptili is served at, by default the one of the settings."""
    settings = get_settings()
    bound = settings.host if host is None else host
    hosts = allowed_hosts(bound, settings.allowed_hosts.split(","))
    # The API page is served by api_docs below, so it can use the CSP nonce.
    app = FastAPI(title="ptili", docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def security(request: Request, call_next) -> Response:  # noqa: ANN001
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

    keep_other_sites_out(app, hosts)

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
