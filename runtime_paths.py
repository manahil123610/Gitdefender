"""Writable runtime paths.

All runtime files (LLM cache, downloaded PR files, upload scan folder, tool temp
files) live under /tmp on Linux/macOS (including Vercel and Docker). On Windows
they use the OS temp folder. GITDEFENDER_CACHE_DIR overrides the cache folder.
Nothing is written into the project directory at runtime.
"""
from __future__ import annotations

import os
import tempfile
import time
from contextvars import ContextVar
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONTAINER_CACHE_DIR = "/tmp/gitdefender-cache"

# Per-request deadline (time.monotonic() timestamp) for the API's hard timeout.
_deadline: ContextVar[float | None] = ContextVar("gitdefender_deadline", default=None)


def set_deadline(deadline: float | None) -> None:
    _deadline.set(deadline)


def remaining_time() -> float | None:
    deadline = _deadline.get()
    if deadline is None:
        return None
    return deadline - time.monotonic()


def temp_dir() -> str:
    """Temp root for subprocess temp files (bandit, pytest)."""
    if os.name == "nt":
        return tempfile.gettempdir()
    return "/tmp"


def cache_dir() -> Path:
    """Folder for LLM cache, downloaded PR files and the upload scan folder."""
    override = (os.getenv("GITDEFENDER_CACHE_DIR") or "").strip()
    if override:
        return Path(override)
    if os.name == "nt":
        return Path(tempfile.gettempdir()) / "gitdefender-cache"
    return Path(CONTAINER_CACHE_DIR)
