"""Minimal HTTP client with retries and explicit, actionable errors.

No third-party HTTP dependency is required, which keeps the ML pipeline
portable.  Every failure raises :class:`ProviderError` carrying the provider
name and a human-readable reason so the platform can surface *why* a dataset
could not be imported instead of silently showing empty pages.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("generx.ml.http")

DEFAULT_TIMEOUT = 30
DEFAULT_RETRIES = 3
RETRY_STATUS = {429, 500, 502, 503, 504, 522, 524}


class ProviderError(RuntimeError):
    """Raised when an external biomedical provider cannot serve a request."""

    def __init__(self, provider: str, message: str, *, status: int | None = None, url: str = ""):
        self.provider = provider
        self.status = status
        self.url = url
        super().__init__(f"[{provider}] {message}" + (f" (HTTP {status})" if status else ""))


class JsonHttpClient:
    """Small JSON-over-HTTP helper. ``requests`` is used when available."""

    def __init__(self, provider: str, timeout: int = DEFAULT_TIMEOUT, retries: int = DEFAULT_RETRIES, user_agent: str = "GeneRxAI/1.0 (research prototype)"):
        self.provider = provider
        self.timeout = timeout
        self.retries = retries
        self.user_agent = user_agent

    # ------------------------------------------------------------------ api
    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> Any:
        if params:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{urllib.parse.urlencode(params, doseq=True)}"
        return self._request("GET", url, None, headers)

    def post_json(self, url: str, payload: dict, headers: dict | None = None) -> Any:
        body = json.dumps(payload).encode("utf-8")
        merged = {"Content-Type": "application/json"}
        merged.update(headers or {})
        return self._request("POST", url, body, merged)

    # ------------------------------------------------------------ internals
    def _request(self, method: str, url: str, body: bytes | None, headers: dict | None):
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            request = urllib.request.Request(url, data=body, method=method)
            request.add_header("User-Agent", self.user_agent)
            request.add_header("Accept", "application/json")
            for key, value in (headers or {}).items():
                request.add_header(key, value)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read()
                    if not raw:
                        return None
                    try:
                        return json.loads(raw.decode("utf-8"))
                    except json.JSONDecodeError as exc:
                        snippet = raw[:200].decode("utf-8", "replace")
                        raise ProviderError(
                            self.provider,
                            f"Response was not valid JSON: {snippet}",
                            url=url,
                        ) from exc
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read()[:400].decode("utf-8", "replace")
                except Exception:  # pragma: no cover
                    detail = ""
                last_error = ProviderError(
                    self.provider,
                    f"{exc.reason} — {detail}" if detail else str(exc.reason),
                    status=exc.code,
                    url=url,
                )
                if exc.code not in RETRY_STATUS:
                    raise last_error
                logger.warning("%s HTTP %s on %s (attempt %s/%s)", self.provider, exc.code, url, attempt, self.retries)
            except urllib.error.URLError as exc:
                last_error = ProviderError(self.provider, f"Network error: {exc.reason}", url=url)
                logger.warning("%s network error on %s (attempt %s/%s)", self.provider, exc.reason, attempt, self.retries)
            except TimeoutError as exc:
                last_error = ProviderError(self.provider, "Request timed out", url=url)
                logger.warning("%s timeout on %s (attempt %s/%s)", self.provider, url, attempt, self.retries)

            if attempt < self.retries:
                time.sleep(min(2 ** attempt, 8))

        raise last_error or ProviderError(self.provider, "Unknown failure", url=url)
