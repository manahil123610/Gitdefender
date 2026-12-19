"""OpenAI-compatible LLM wrapper: env config, disk cache, retries, graceful failure.

Never logs or prints configuration values.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from runtime_paths import cache_dir, remaining_time

load_dotenv()

ROOT = Path(__file__).resolve().parent
CACHE_DIR = cache_dir()
# 5 attempts in total: the first call plus 4 retries.
RETRY_WAITS = (20, 40, 60, 90)
REQUEST_TIMEOUT = 60.0


class LLMError(RuntimeError):
    """Raised when the LLM is not configured, unreachable, or returns unusable output."""


# Set after an authentication failure so later agents degrade immediately.
_auth_error: str | None = None


def _config() -> tuple[str, str, str]:
    base = (os.getenv("LLM_BASE_URL") or "").strip() or "https://api.openai.com/v1"
    key = (os.getenv("LLM_API_KEY") or "").strip()
    model = (os.getenv("MODEL_NAME") or "").strip()
    return base, key, model


def _looks_placeholder(value: str) -> bool:
    low = value.lower()
    return (
        not value
        or "placeholder" in low
        or "changeme" in low
        or low.startswith("your")
        or low in {"sk-...", "none", "null"}
        or "<" in low
    )


def is_configured() -> bool:
    """True when a usable API key and model name are present. Prints nothing."""
    _, key, model = _config()
    return not _looks_placeholder(key) and not _looks_placeholder(model)


def _cache_path(cache_key: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"llm_{cache_key}.json"


def chat(prompt: str, system: str | None = None) -> str:
    """Return the model's text response. Raises LLMError on any failure."""
    global _auth_error
    base, key, model = _config()
    if not is_configured():
        raise LLMError("LLM_API_KEY or MODEL_NAME is missing or still a placeholder")
    if _auth_error:
        raise LLMError(_auth_error)

    digest = hashlib.sha256(
        f"{model}\n{system or ''}\n{prompt}".encode("utf-8", errors="replace")
    ).hexdigest()
    path = _cache_path(digest)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))["response"]
        except Exception:
            pass  # corrupt cache entry: fall through and fetch again

    try:
        from openai import OpenAI
    except Exception as exc:  # pragma: no cover - dependency is in requirements
        raise LLMError(f"openai package unavailable: {exc}") from exc

    client = OpenAI(base_url=base, api_key=key, timeout=REQUEST_TIMEOUT, max_retries=0)
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    last_error = "unknown error"
    for attempt in range(len(RETRY_WAITS) + 1):
        remaining = remaining_time()
        if remaining is not None and remaining <= 0:
            raise LLMError("analysis timed out")
        attempt_timeout = REQUEST_TIMEOUT if remaining is None else max(0.1, min(REQUEST_TIMEOUT, remaining))
        try:
            response = client.chat.completions.create(
                model=model, messages=messages, temperature=0, timeout=attempt_timeout
            )
            text = (response.choices[0].message.content or "").strip()
            if not text:
                raise LLMError("LLM returned an empty response")
            path.write_text(
                json.dumps({"model": model, "response": text}, ensure_ascii=False),
                encoding="utf-8",
            )
            return text
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            name = type(exc).__name__
            message = str(exc)
            is_auth = (
                status in (401, 403)
                or "AuthenticationError" in name
                or "PermissionDenied" in name
            )
            if is_auth:
                _auth_error = (
                    f"LLM authentication failed ({status or name}); LLM calls disabled"
                )
                raise LLMError(_auth_error) from exc
            is_rate_limit = status == 429 or "RateLimit" in name
            is_timeout = (
                "Timeout" in name
                or "APIConnectionError" in name
                or "ConnectionError" in name
            )
            if isinstance(exc, LLMError):
                last_error = message
                break
            if (is_rate_limit or is_timeout) and attempt < len(RETRY_WAITS):
                wait = RETRY_WAITS[attempt]
                remaining = remaining_time()
                if remaining is not None:
                    if remaining <= 0:
                        raise LLMError("analysis timed out") from exc
                    wait = min(wait, remaining)
                time.sleep(wait)
                continue
            if is_rate_limit:
                last_error = "rate limited (429) after 5 attempts"
            elif is_timeout:
                last_error = f"timeout after 5 attempts ({name})"
            else:
                last_error = f"{name}: {message[:160]}"
            break
    raise LLMError(last_error)


def extract_json(text: str) -> Any:
    """Find and decode the first JSON object or array in a text response."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char in "[{":
            try:
                obj, _ = decoder.raw_decode(cleaned[index:])
                return obj
            except json.JSONDecodeError:
                continue
    raise LLMError("LLM did not return valid JSON")


def chat_json(prompt: str, system: str | None = None) -> Any:
    """Call the model and parse its answer as JSON. Raises LLMError on failure."""
    return extract_json(chat(prompt, system))
