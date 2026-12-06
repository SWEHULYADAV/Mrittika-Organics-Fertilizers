from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import delete, select
from starlette.middleware.base import BaseHTTPMiddleware

from app.auth.models import WebSession
from app.core.config import get_settings
from app.database.session import SessionLocal


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class DatabaseSessionMiddleware(BaseHTTPMiddleware):
    """Database-backed opaque sessions with idle and absolute expiry windows."""

    def __init__(self, app, *, cookie_name: str = "session_id", max_age: int | None = None):
        super().__init__(app)
        self.cookie_name = cookie_name
        self.settings = get_settings()
        self.max_age = max_age or self.settings.session_idle_seconds
        self.absolute_age = self.settings.session_absolute_seconds

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Static assets and media never read or mutate session state; skipping the
        # database-backed session lookup here removes two DB roundtrips per asset.
        if request.url.path.startswith(("/static/", "/media/")):
            request.scope["session"] = {}
            return await call_next(request)

        raw_token = request.cookies.get(self.cookie_name)
        session_data: dict[str, object] = {}
        digest: str | None = None
        now = datetime.now(UTC)

        if raw_token and 32 <= len(raw_token) <= 128:
            digest = self._digest(raw_token)
            with SessionLocal() as db:
                row = db.scalar(
                    select(WebSession).where(
                        WebSession.id == digest,
                        WebSession.expires_at > now,
                    )
                )
                if row and now < _as_utc(row.created_at) + timedelta(seconds=self.absolute_age):
                    session_data = dict(row.data or {})
                else:
                    db.execute(delete(WebSession).where(WebSession.id == digest))
                    db.commit()
                    raw_token = None
                    digest = None

        request.scope["session"] = session_data
        response = await call_next(request)
        after = request.scope.get("session", {})
        rotate = bool(request.scope.pop("session_rotate", False))

        with SessionLocal() as db:
            if rotate and digest:
                db.execute(delete(WebSession).where(WebSession.id == digest))
                db.commit()
                raw_token = None
                digest = None
            if not after:
                if digest:
                    db.execute(delete(WebSession).where(WebSession.id == digest))
                    db.commit()
                response.delete_cookie(self.cookie_name, path="/")
                return response

            created_at = now
            existing = db.get(WebSession, digest) if (raw_token and digest) else None
            if existing is not None:
                # Skip the rewrite when nothing changed and the idle window is
                # still more than half remaining: saves a write transaction on
                # most requests while keeping the sliding expiry honest.
                if dict(existing.data or {}) == dict(after):
                    remaining_seconds = (_as_utc(existing.expires_at) - now).total_seconds()
                    if remaining_seconds > self.max_age / 2:
                        return response
                created_at = _as_utc(existing.created_at)
                existing.data = dict(after)
                row = existing
            else:
                if not raw_token or not digest:
                    raw_token = secrets.token_urlsafe(48)
                    digest = self._digest(raw_token)
                row = WebSession(id=digest, data=dict(after), expires_at=now)
                db.add(row)

            idle_expiry = now + timedelta(seconds=self.max_age)
            absolute_expiry = created_at + timedelta(seconds=self.absolute_age)
            row.expires_at = min(idle_expiry, absolute_expiry)
            db.commit()

            remaining = max(1, int((row.expires_at - now).total_seconds()))
            response.set_cookie(
                self.cookie_name,
                raw_token,
                max_age=min(self.max_age, remaining),
                httponly=True,
                secure=self.settings.session_https_only,
                samesite="lax",
                path="/",
            )
        return response
