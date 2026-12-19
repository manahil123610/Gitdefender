
"""FastAPI app for GitDefender."""

import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent

# Load environment variables before importing agents or graph.
load_dotenv(ROOT / ".env")

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from graph import stream
from repo_agent import (
    MAX_DIFF,
    PR_RE,
    get_github_token,
    github_headers,
    github_token_log_line,
    token_type,
)


TIMEOUT_S = 240
RATE_LIMIT = 5
RATE_WINDOW = 3600

_hits: dict[str, list[float]] = {}

_startup_log = logging.getLogger("gitdefender.startup")
_startup_log.setLevel(logging.INFO)
_startup_log.propagate = False
if not _startup_log.handlers:
    _startup_handler = logging.StreamHandler()
    _startup_handler.setFormatter(logging.Formatter("%(message)s"))
    _startup_log.addHandler(_startup_handler)


@asynccontextmanager
async def lifespan(_app):
    _startup_log.info(github_token_log_line())
    yield


app = FastAPI(title="GitDefender", lifespan=lifespan)


def sse(name: str, data) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def rate_limited(request: Request) -> bool:
    ip = (
        request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )

    now = time.time()
    recent = [
        t for t in _hits.get(ip, [])
        if now - t < RATE_WINDOW
    ]

    if len(recent) >= RATE_LIMIT:
        _hits[ip] = recent
        return True

    recent.append(now)
    _hits[ip] = recent
    return False


def error_response(message: str, status: int = 400):
    return JSONResponse({"error": message}, status_code=status)


@app.get("/healthz")
def healthz():
    return {"ok": True}


def _is_localhost(host: str) -> bool:
    return host in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


@app.get("/api/diag/github")
def diag_github(request: Request):
    host = request.client.host if request.client else ""
    if not _is_localhost(host):
        return JSONResponse({"error": "Not Found"}, status_code=404)

    token = get_github_token()
    rate = {"limit": None, "remaining": None, "reset": None}
    authenticated = False
    try:
        response = requests.get(
            "https://api.github.com/rate_limit",
            headers=github_headers(token),
            timeout=10,
        )
        if response.status_code == 200:
            authenticated = bool(token)
            data = response.json()
            core = data.get("rate") or (data.get("resources") or {}).get("core") or {}
            rate = {
                "limit": core.get("limit"),
                "remaining": core.get("remaining"),
                "reset": core.get("reset"),
            }
    except (requests.RequestException, ValueError, AttributeError):
        pass

    return {
        "token_configured": bool(token),
        "token_type": token_type(token),
        "authenticated": authenticated,
        "rate_limit": rate,
    }


@app.post("/api/analyze")
async def analyze(request: Request):
    ctype = request.headers.get("content-type", "")

    source = ""
    diff = ""
    demo = False

    try:
        if ctype.startswith("multipart/"):
            form = await request.form()
            up = form.get("file")

            if up is None or not hasattr(up, "read"):
                return error_response(
                    "Attach a .diff file in the 'file' field"
                )

            raw = await up.read(MAX_DIFF + 1)

            if len(raw) > MAX_DIFF:
                return error_response(
                    "Diff is larger than 500 KB", 413
                )

            diff = raw.decode("utf-8", errors="replace")
            source = "uploaded diff"

        else:
            body = await request.json()

            if not isinstance(body, dict):
                return error_response(
                    "Request body must be JSON or a multipart upload"
                )

            demo = bool(body.get("demo"))
            source = str(body.get("pr_url", "")).strip()

            if not demo and not PR_RE.match(source):
                return error_response(
                    "Enter a pull request URL like "
                    "https://github.com/owner/repo/pull/123"
                )

    except (ValueError, KeyError):
        return error_response(
            "Request body must be JSON or a multipart upload"
        )

    recorded = ROOT / "demo_result.json"
    replay = demo and recorded.exists()

    if demo:
        source = "demo: sample_pr.diff"
        diff = (ROOT / "sample_pr.diff").read_text(
            encoding="utf-8"
        )

    if not replay and rate_limited(request):
        return error_response(
            "Rate limit: 5 analyses per hour per address. Try again later.",
            429,
        )

    def events():
        started = time.time()

        try:
            if replay:
                result = json.loads(
                    recorded.read_text(encoding="utf-8")
                )

                for ev in result["trace"]:
                    time.sleep(0.4)
                    yield sse("agent", ev)

                yield sse("result", result)

            else:
                for kind, data in stream(
                    source=source,
                    diff=diff,
                    demo=demo,
                ):
                    if time.time() - started > TIMEOUT_S:
                        raise TimeoutError(
                            "The analysis exceeded the 4 minute limit"
                        )

                    yield sse(kind, data)

        except Exception as e:
            yield sse("error", {"message": str(e)[:300]})

        yield sse("done", {})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# Serve the frontend.
for directory in ("public", "static"):
    if (ROOT / directory).is_dir():
        app.mount(
            "/",
            StaticFiles(
                directory=ROOT / directory,
                html=True,
            ),
            name="site",
        )
        break
