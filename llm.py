"""OpenAI-compatible chat client with retries and an on-disk cache.

Settings come from environment variables first, then .env:
LLM_BASE_URL, LLM_API_KEY, MODEL_NAME.
"""
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:  # python-dotenv is optional at runtime
    pass


class LLMUnavailable(Exception):
    pass


def available() -> bool:
    return bool(os.getenv("LLM_API_KEY"))


def _cache_dir() -> Path:
    d = Path(os.getenv("CACHE_DIR") or Path(tempfile.gettempdir()) / "gitdefender-cache")
    d.mkdir(parents=True, exist_ok=True)
    return d


def ask(prompt: str, system: str = "You are a careful senior code reviewer. Be concise and precise.",
        retries: int = 3) -> str:
    if not available():
        raise LLMUnavailable("LLM_API_KEY is not set")
    base = os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    model = os.getenv("MODEL_NAME", "nvidia/nemotron-3.5-lightning:free")
    cache_file = _cache_dir() / (hashlib.sha256(f"{model}\n{system}\n{prompt}".encode()).hexdigest() + ".txt")
    if cache_file.exists():
        return cache_file.read_text(encoding="utf-8")

    waits = [8, 20, 40]
    last_error = "unknown error"
    for attempt in range(retries + 1):
        try:
            r = requests.post(
                f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}",
                         "Content-Type": "application/json"},
                json={"model": model, "temperature": 0,
                      "messages": [{"role": "system", "content": system},
                                   {"role": "user", "content": prompt}]},
                timeout=60,
            )
            if r.status_code in (429, 500, 502, 503, 504):
                last_error = f"HTTP {r.status_code}"
            else:
                r.raise_for_status()
                text = r.json()["choices"][0]["message"]["content"] or ""
                cache_file.write_text(text, encoding="utf-8")
                return text
        except requests.RequestException as e:
            last_error = str(e)[:200]
        except (KeyError, IndexError, ValueError) as e:
            last_error = f"unexpected response: {e}"
        if attempt < retries:
            time.sleep(waits[attempt])
    raise LLMUnavailable(last_error)


def extract_json(text: str):
    """Pull the first JSON value out of a model answer (handles code fences)."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    s = m.group(1) if m else text
    starts = [i for i in (s.find("["), s.find("{")) if i >= 0]
    if not starts:
        raise ValueError("no JSON in model answer")
    obj, _ = json.JSONDecoder().raw_decode(s[min(starts):])
    return obj
