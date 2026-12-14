"""Rate limiting and audit-trail middleware.

Both middleware classes are deliberately fail-open: a hardened deployment
should never become unavailable because the rate-limit cache is unreachable.
"""
from __future__ import annotations

import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

logger = logging.getLogger("generx.security")

EXEMPT_PREFIXES = ("/static/", "/media/", "/healthz/", "/django-admin/jsi18n/")


class RateLimitMiddleware:
    """Simple per-identity fixed-window rate limiter backed by the cache."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.limit = getattr(settings, "RATE_LIMIT_REQUESTS_PER_MINUTE", 120)

    def __call__(self, request):
        path = request.path
        if any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES):
            return self.get_response(request)

        if request.user.is_authenticated:
            identity = f"user:{request.user.pk}"
        else:
            forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
            ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "unknown")
            identity = f"ip:{ip}"

        window = int(time.time() // 60)
        key = f"ratelimit:{identity}:{window}"
        try:
            count = cache.get_or_set(key, 0, timeout=90)
            count = cache.incr(key) if count else 1
            if count == 1:
                cache.set(key, 1, timeout=90)
            if count > self.limit:
                logger.warning("Rate limit exceeded for %s on %s", identity, path)
                if request.path.startswith("/api/"):
                    return JsonResponse(
                        {"error": "rate_limited", "detail": "Too many requests. Please slow down."},
                        status=429,
                    )
        except Exception:  # pragma: no cover - cache backend unavailable
            logger.debug("Rate limiter skipped: cache backend unavailable", exc_info=True)

        return self.get_response(request)


class AuditLogMiddleware:
    """Records security-relevant outcomes without touching the ORM on every hit."""

    AUDITED_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            self._maybe_log(request, response)
        except Exception:  # pragma: no cover - never break the response cycle
            logger.exception("Audit logging failed")
        return response

    def _maybe_log(self, request, response):
        path = request.path
        if any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES):
            return
        status = getattr(response, "status_code", 200)

        from apps.administration.models import AuditLog

        if status == 403:
            AuditLog.record(
                AuditLog.Action.PERMISSION_DENIED,
                user=getattr(request, "user", None),
                request=request,
                description=f"{request.method} {path} denied",
                status_code=status,
            )
            return

        if request.method not in self.AUDITED_METHODS or status >= 500:
            return
        if path.startswith("/accounts/login") or path.startswith("/accounts/register"):
            return  # handled explicitly by the auth views

        AuditLog.record(
            AuditLog.Action.CONFIG_CHANGED
            if "/administration/" in path
            else AuditLog.Action.PREDICTION,
            user=getattr(request, "user", None),
            request=request,
            description=f"{request.method} {path}",
            status_code=status,
        )
