"""Writable runtime paths.

In a container (such as Hugging Face Spaces) every writable file lives under /tmp.
The override variable GITDEFENDER_CACHE_DIR wins when set; Docker sets it to
/tmp/gitdefender-cache. Local runs keep using the project's .cache folder.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONTAINER_CACHE_DIR = "/tmp/gitdefender-cache"


def _in_container() -> bool:
    if (os.getenv("GITDEFENDER_CONTAINER") or "").strip() == "1":
        return True
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def cache_dir() -> Path:
    """Folder for LLM cache, downloaded PR files and the upload scan folder."""
    override = (os.getenv("GITDEFENDER_CACHE_DIR") or "").strip()
    if override:
        return Path(override)
    if _in_container():
        return Path(CONTAINER_CACHE_DIR)
    return ROOT / ".cache"
