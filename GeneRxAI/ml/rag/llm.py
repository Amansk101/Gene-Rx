"""LLM client abstraction for grounded answer generation.

The client talks to any OpenAI-compatible ``/chat/completions`` endpoint over
``urllib`` (no new dependency).  It never fabricates a response: when the LLM is
not configured, unreachable, or returns an unusable payload it raises
:class:`LlmError` so the orchestrator can fall back to a retrieval-only digest.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

logger = logging.getLogger("generx.ml.rag.llm")

#: Providers that run locally and therefore do not require an API key.
_LOCAL_PROVIDERS = {"ollama", "local"}
#: Values of ``LLM_CONFIG['provider']`` that mean "no LLM configured".
_NONE_PROVIDERS = {"", "none"}


class LlmError(RuntimeError):
    """Raised when an LLM request cannot be completed."""


def _llm_config() -> dict:
    """Return ``settings.LLM_CONFIG`` or an empty dict outside Django."""
    try:
        from django.conf import settings

        return dict(getattr(settings, "LLM_CONFIG", {}) or {})
    except Exception:  # pragma: no cover - defensive (Django not configured)
        return {}


def _provider_name(config: dict | None = None) -> str:
    config = config if config is not None else _llm_config()
    return str(config.get("provider") or "none").strip().lower()


def llm_available() -> bool:
    """True only when a usable LLM provider is configured.

    Requires a provider other than ``""``/``"none"`` *and* an API key — except
    for local providers (``ollama``/``local``), which need only a base URL.
    """
    config = _llm_config()
    provider = _provider_name(config)
    if provider in _NONE_PROVIDERS:
        return False
    if provider in _LOCAL_PROVIDERS:
        return bool(str(config.get("base_url") or "").strip())
    return bool(str(config.get("api_key") or "").strip())


def complete(system_prompt: str, user_prompt: str, *, max_tokens: int = 700) -> str:
    """Send a chat completion request and return the assistant message text.

    Raises :class:`LlmError` on any failure — a response is never invented.
    """
    config = _llm_config()
    provider = _provider_name(config)
    if provider in _NONE_PROVIDERS:
        raise LlmError(f"No LLM provider is configured (LLM_PROVIDER={provider or 'none'}).")

    base_url = str(config.get("base_url") or "").strip()
    if not base_url:
        raise LlmError("LLM base_url is not configured.")

    api_key = str(config.get("api_key") or "").strip()
    if not api_key and provider not in _LOCAL_PROVIDERS:
        raise LlmError(f"No API key is configured for LLM provider '{provider}'.")

    try:
        timeout = float(config.get("timeout") or 45)
    except (TypeError, ValueError):
        timeout = 45.0

    url = base_url.rstrip("/") + "/chat/completions"
    model = str(config.get("model") or "gpt-4o-mini")

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": int(max_tokens),
        "temperature": 0.0,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read()[:400].decode("utf-8", "replace")
        except Exception:  # pragma: no cover - defensive
            detail = ""
        raise LlmError(
            f"LLM request failed with HTTP {exc.code}" + (f": {detail}" if detail else "")
        ) from exc
    except urllib.error.URLError as exc:
        raise LlmError(f"LLM request failed: {exc.reason}") from exc
    except Exception as exc:  # noqa: BLE001 - surface any transport failure
        raise LlmError(f"LLM request failed: {exc}") from exc

    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LlmError("LLM response was not valid JSON.") from exc

    try:
        content = parsed["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("LLM response did not contain an assistant message.") from exc

    if not isinstance(content, str) or not content.strip():
        raise LlmError("LLM returned an empty response.")
    return content.strip()
