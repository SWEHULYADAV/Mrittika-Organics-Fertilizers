from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        supplied_request_id = request.headers.get("X-Request-ID", "")[:128]
        if supplied_request_id and all(character.isalnum() or character in "-._" for character in supplied_request_id):
            request_id = supplied_request_id
        else:
            # Ignore client-supplied junk: control characters would break the
            # response headers and poison log pipelines.
            request_id = str(uuid.uuid4())
        nonce = secrets.token_urlsafe(18)
        request.state.request_id = request_id
        request.state.csp_nonce = nonce
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
        settings = get_settings()
        csp = (
            "default-src 'self'; img-src 'self' data:; "
            f"style-src 'self' 'nonce-{nonce}' https://fonts.googleapis.com; "
            f"script-src 'self' 'nonce-{nonce}'; "
            "font-src 'self' https://fonts.gstatic.com; connect-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
        )
        if settings.app_env == "production":
            csp += "; upgrade-insecure-requests"
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        response.headers["Content-Security-Policy"] = csp

        path = request.url.path
        sensitive = (
            # Substring match so locale-prefixed admin URLs (/en/admin/...) are covered too.
            "/admin" in path
            or path.startswith("/api/")
            or "/cart" in path
            or "/checkout" in path
            or "/orders/" in path
            or "/bill/" in path
            or "/customer/" in path
            or "/wholesale/account" in path
            or "/wholesale/setup/" in path
            or "/wholesale/login" in path
        )
        is_document_download = response.headers.get("content-type", "").startswith("application/pdf")
        if sensitive or is_document_download or response.status_code >= 400:
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        elif path.startswith(("/static/", "/media/")):
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        elif response.headers.get("content-type", "").startswith("text/html"):
            # HTML may contain a CSRF token, so browsers can cache privately but shared caches cannot.
            response.headers.setdefault("Cache-Control", "private, max-age=0, must-revalidate")
        return response
