"""Request correlation, security headers, timing and optional shared-secret auth."""
from __future__ import annotations

import logging
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.logging_setup import new_request_id, request_id_var

log = logging.getLogger("truckauto.http")

# Routes that mutate state. Protected only when API_KEY is configured.
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
AUTH_EXEMPT_PREFIXES = ("/api/fetch/jobs",)  # stop/start are handled by the UI directly


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or new_request_id()
        token = request_id_var.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error %s %s", request.method, request.url.path)
            raise
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            request_id_var.reset(token)

        response.headers["X-Request-ID"] = rid
        response.headers["X-Response-Time-ms"] = str(duration_ms)
        if settings.debug:
            log.info("%s %s → %s in %sms", request.method, request.url.path,
                     response.status_code, duration_ms)
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        if not settings.debug:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class ApiKeyMiddleware(BaseHTTPMiddleware):
    """Optional shared secret for write operations. No-op unless API_KEY is set."""

    async def dispatch(self, request: Request, call_next):
        if not settings.api_key:
            return await call_next(request)
        path = request.url.path
        if (
            request.method in WRITE_METHODS
            and path.startswith("/api/")
            and not path.startswith(AUTH_EXEMPT_PREFIXES)
        ):
            supplied = request.headers.get("X-API-Key", "")
            if supplied != settings.api_key:
                return JSONResponse({"detail": "Invalid or missing X-API-Key"}, status_code=401)
        return await call_next(request)
