"""Vercel entrypoint: exposes the FastAPI app defined in api.py."""
import sys

sys.dont_write_bytecode = True

from api import app  # noqa: E402,F401
