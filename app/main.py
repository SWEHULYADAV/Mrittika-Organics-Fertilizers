from __future__ import annotations

# Allow `python app/main.py` from either the project root or the app directory.
if __name__ == "__main__" and (__package__ is None or __package__ == ""):
    import os
    import sys
    from pathlib import Path

    _ROOT = Path(__file__).resolve().parents[1]
    os.chdir(_ROOT)
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

import app.database.models
from app.admin.routes import router as admin_router
from app.background import background_jobs_enabled, run_background_jobs
from app.bootstrap import database_revision_is_current, prepare_database_once_for_app
from app.core.config import get_settings
from app.core.middleware import SecurityHeadersMiddleware
from app.core.session_middleware import DatabaseSessionMiddleware
from app.database.base import Base
from app.database.session import SessionLocal, engine
from app.routes import router as public_router
from app.settings.service import DEFAULTS, get_public_settings
from app.web import template_context, templates

logger = logging.getLogger("app.request")


def safe_public_settings() -> dict[str, object]:
    """Return public defaults even when the database is unavailable.

    Error pages must never trigger a second database exception that hides the
    original problem.
    """
    try:
        with SessionLocal() as db:
            return get_public_settings(db)
    except SQLAlchemyError:
        values = dict(DEFAULTS)
        values["features"] = {}
        return values


def create_app(*, create_tables: bool = False) -> FastAPI:
    settings = get_settings()
    if create_tables:
        Base.metadata.create_all(bind=engine)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        del application
        prepare_database_once_for_app()
        task = asyncio.create_task(run_background_jobs()) if background_jobs_enabled() else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title=settings.app_name,
        debug=settings.app_debug,
        docs_url="/docs" if settings.expose_api_docs else None,
        redoc_url="/redoc" if settings.expose_api_docs else None,
        openapi_url="/openapi.json" if settings.expose_api_docs else None,
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=800)
    app.add_middleware(SecurityHeadersMiddleware)
    # Registered last so it runs outermost: forged Host headers are rejected
    # before any database session work happens.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.hosts)
    app.add_middleware(DatabaseSessionMiddleware)

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    public_media_dir = settings.media_dir / "public"
    public_media_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(public_media_dir)), name="media")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> RedirectResponse:
        return RedirectResponse(url="/static/img/brand-mark.svg", status_code=307)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
            migrations_current = database_revision_is_current()
            if not migrations_current and settings.app_env != "test":
                raise HTTPException(status_code=503, detail="Database migrations are not current")
        except SQLAlchemyError as exc:
            raise HTTPException(status_code=503, detail="Database is not ready") from exc
        return {"status": "ready", "database": "ok", "migrations": "current", "ai": "optional"}

    app.include_router(admin_router)
    app.include_router(public_router)

    @app.exception_handler(404)
    async def not_found(request: Request, exc: Exception) -> HTMLResponse:
        del exc
        locale = next((code for code in ("kn", "te") if request.url.path.startswith(f"/{code}/")), "en")
        return templates.TemplateResponse(
            request,
            "errors/404.html",
            template_context(request, site=safe_public_settings(), locale=locale),
            status_code=404,
        )

    @app.exception_handler(403)
    @app.exception_handler(429)
    async def permission_or_throttled(request: Request, exc: Exception) -> HTMLResponse:
        status_code = exc.status_code if isinstance(exc, HTTPException) else 500
        detail = exc.detail if isinstance(exc, HTTPException) else "Request failed"
        locale = next((code for code in ("kn", "te") if request.url.path.startswith(f"/{code}/")), "en")
        template = "errors/403.html" if status_code == 403 else "errors/429.html"
        return templates.TemplateResponse(
            request,
            template,
            template_context(request, site=safe_public_settings(), locale=locale, detail=str(detail)),
            status_code=status_code,
        )

    @app.exception_handler(500)
    async def internal_error(request: Request, exc: Exception) -> HTMLResponse:
        # Full traceback goes to the server log with the request id so support
        # can correlate a user-reported failure; the response itself stays generic.
        logger.exception(
            "Unhandled server error path=%s request_id=%s",
            request.url.path,
            getattr(request.state, "request_id", "-"),
        )
        locale = next((code for code in ("kn", "te") if request.url.path.startswith(f"/{code}/")), "en")
        return templates.TemplateResponse(
            request,
            "errors/500.html",
            template_context(request, site=safe_public_settings(), locale=locale),
            status_code=500,
        )

    return app


app = create_app()


if __name__ == "__main__":
    import runpy

    runpy.run_path(str(Path(__file__).resolve().parents[1] / "main.py"), run_name="__main__")
