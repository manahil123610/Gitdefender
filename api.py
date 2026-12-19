"""Gitdefender HTTP API and static frontend server (FastAPI).

Single-request streaming: POST /api/analyze runs the analysis in the request and
streams Server-Sent Events (agent events, one result event, then done), so it
works on serverless hosts such as Vercel with no job store or background jobs.

Run locally with: uvicorn index:app --port 8000 (or uvicorn api:app --port 8000)
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import UploadFile as StarletteUploadFile

BASE_DIR = Path(__file__).resolve().parent
# Host environment variables take precedence; .env only fills in what is missing.
load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

from graph import get_graph  # noqa: E402
from runtime_paths import cache_dir, set_deadline  # noqa: E402
from state import GitState, TraceEvent  # noqa: E402

PUBLIC_DIR = BASE_DIR / "public"
DEMO_RESULT_PATH = BASE_DIR / "demo_result.json"
# Delay between replayed trace events so the live trace still animates.
DEMO_REPLAY_DELAY_SECONDS = 0.4
# Hard request timeout; Vercel Hobby allows up to 300 s per request.
REQUEST_TIMEOUT_SECONDS = 240.0
TIMEOUT_MESSAGE = "Analysis timed out after 240 seconds."
# Writable cache lives under /tmp (or the OS temp folder on Windows).
EMPTY_SCAN_ROOT = cache_dir() / "upload_scan_empty"

MAX_DIFF_BYTES = 500 * 1024
MAX_JSON_BYTES = 16 * 1024
RATE_LIMIT = 5
RATE_WINDOW_SECONDS = 3600.0

PR_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?$")
DIFF_HEADER_RE = re.compile(r"^diff --git a/(.*?) b/(.*?)\s*$")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")

LLM_WARNING = "Language model unavailable: showing static analysis only."
NOT_RUN_SUMMARY = "not run: submitted code is never executed on this server"

app = FastAPI(title="Gitdefender", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    """Pre-stream errors use a plain JSON body: {"error": "..."}."""
    headers = dict(exc.headers) if exc.headers else None
    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)}, headers=headers)


# --------------------------------------------------------------------------- #
# Diff parsing for the diff viewer
# --------------------------------------------------------------------------- #

def parse_diff_lines(diff_text: str) -> list[dict]:
    """Parse a unified git diff into per-file records with line-numbered rows."""
    files: list[dict] = []
    current: dict | None = None
    old_line = new_line = 0
    in_hunk = False

    for raw in (diff_text or "").splitlines():
        header = DIFF_HEADER_RE.match(raw)
        if header:
            a_path, b_path = header.group(1), header.group(2)
            if b_path == "/dev/null":
                current = {"path": a_path, "status": "removed"}
            elif a_path == "/dev/null":
                current = {"path": b_path, "status": "added"}
            else:
                current = {"path": b_path, "status": "modified"}
            current.update({
                "added_lines": 0, "removed_lines": 0,
                "binary": False, "skipped_reason": "", "lines": [],
            })
            files.append(current)
            in_hunk = False
            continue
        if current is None:
            continue

        if not in_hunk:
            if raw.startswith("new file mode"):
                current["status"] = "added"
            elif raw.startswith("deleted file mode"):
                current["status"] = "removed"
            elif raw.startswith("rename to "):
                current["status"] = "renamed"
                current["path"] = raw[len("rename to "):].strip()
            elif raw.startswith("Binary files ") or raw.startswith("GIT binary patch"):
                current["binary"] = True
                current["skipped_reason"] = "binary"
            hunk = HUNK_RE.match(raw)
            if hunk:
                old_line, new_line = int(hunk.group(1)), int(hunk.group(3))
                in_hunk = True
                current["lines"].append({"type": "hunk", "old_line": None, "new_line": None, "text": raw})
            continue

        if raw.startswith("@@"):
            hunk = HUNK_RE.match(raw)
            if hunk:
                old_line, new_line = int(hunk.group(1)), int(hunk.group(3))
                current["lines"].append({"type": "hunk", "old_line": None, "new_line": None, "text": raw})
            continue
        if raw.startswith("\\"):
            continue
        if raw.startswith("+"):
            current["lines"].append({"type": "add", "old_line": None, "new_line": new_line, "text": raw[1:]})
            current["added_lines"] += 1
            new_line += 1
        elif raw.startswith("-"):
            current["lines"].append({"type": "remove", "old_line": old_line, "new_line": None, "text": raw[1:]})
            current["removed_lines"] += 1
            old_line += 1
        elif raw.startswith(" ") or raw == "":
            current["lines"].append({"type": "context", "old_line": old_line, "new_line": new_line, "text": raw[1:]})
            old_line += 1
            new_line += 1
    return files


# --------------------------------------------------------------------------- #
# Rate limiting (best-effort, in memory, per client IP and per instance)
# --------------------------------------------------------------------------- #

_rate_lock = threading.Lock()
_rate_hits: dict[str, deque[float]] = {}


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_rate_limit(ip: str) -> tuple[bool, int]:
    """Record one analysis for ip. Returns (allowed, retry_after_seconds)."""
    now = time.monotonic()
    with _rate_lock:
        hits = _rate_hits.setdefault(ip, deque())
        while hits and now - hits[0] >= RATE_WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= RATE_LIMIT:
            retry_after = int(RATE_WINDOW_SECONDS - (now - hits[0])) + 1
            return False, retry_after
        hits.append(now)
        return True, 0


def _rate_limit_error(retry_after: int) -> HTTPException:
    minutes = max(1, (retry_after + 59) // 60)
    return HTTPException(
        status_code=429,
        detail=f"Rate limit reached: {RATE_LIMIT} analyses per IP per hour. Try again in {minutes} minute(s).",
        headers={"Retry-After": str(retry_after)},
    )


# --------------------------------------------------------------------------- #
# Result building and SSE streaming
# --------------------------------------------------------------------------- #

class AnalysisAbort(Exception):
    """Raised inside the stream to end the request with a plain error event."""


def _sse(event_name: str, data: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _trace_to_api(event: TraceEvent) -> dict:
    recheck = (
        event.agent == "risk"
        and event.tool == "feedback"
        and "sending back to security" in event.summary
    )
    return {
        "agent": event.agent,
        "tool": event.tool,
        "duration_ms": int(round(event.duration * 1000)),
        "summary": event.summary,
        "status": "fallback" if event.tool.endswith("fallback") else "done",
        "recheck": recheck,
    }


def _new_trace_events(
    node: str,
    payload: dict,
    emitted_count: int,
    direct_done: set[str],
) -> tuple[list[TraceEvent], int, set[str]]:
    """Work out which trace events in a graph update have not been streamed yet."""
    if node in ("review", "testing"):
        key = "review_event" if node == "review" else "testing_event"
        event = payload.get(key)
        if isinstance(event, TraceEvent):
            return [event], emitted_count, direct_done | {node}
        return [], emitted_count, direct_done

    if node == "security":
        event = payload.get("security_event")
        if isinstance(event, TraceEvent):
            return [event], emitted_count, direct_done | {"security"}
        trace = payload.get("trace")
        if isinstance(trace, list) and trace:
            start = max(emitted_count, 1 + len(direct_done)) if direct_done else emitted_count
            return trace[start:], len(trace), set()
        return [], emitted_count, direct_done

    if node in ("repo", "risk", "report"):
        trace = payload.get("trace")
        if isinstance(trace, list) and trace:
            if direct_done:
                start = max(emitted_count, 1 + len(direct_done))
            else:
                start = emitted_count
            return trace[start:], len(trace), set()
    return [], emitted_count, direct_done


def _risk_label(score: int) -> str:
    if score < 30:
        return "Low"
    if score < 60:
        return "Medium"
    return "High risk"


def _breakdown_rows(state: GitState) -> list[dict]:
    rb = state.risk_breakdown
    return [
        {"factor": "Findings severity", "points": rb.severity_points, "max": 45},
        {"factor": "Auth or payment files touched", "points": rb.sensitive_files_points, "max": 20},
        {"factor": "No tests changed", "points": rb.no_tests_points, "max": 15},
        {"factor": "Diff size", "points": rb.diff_size_points, "max": 15},
    ]


def _build_warnings(state: GitState, trace: list[dict]) -> list[str]:
    warnings: list[str] = []
    if any(str(entry.get("tool", "")).endswith("fallback") for entry in trace):
        warnings.append(LLM_WARNING)
    binary = [c for c in state.changed_files if c.binary]
    if binary:
        word = "file" if len(binary) == 1 else "files"
        warnings.append(f"{len(binary)} {word} skipped: binary.")
    return warnings


def _diff_stats(files: list[dict]) -> dict:
    return {
        "files_changed": len(files),
        "added_lines": sum(int(f.get("added_lines") or 0) for f in files if isinstance(f, dict)),
        "removed_lines": sum(int(f.get("removed_lines") or 0) for f in files if isinstance(f, dict)),
    }


def _ensure_result_fields(result: dict) -> dict:
    """Make sure every result carries the documented top-level fields."""
    files = result.get("files") if isinstance(result.get("files"), list) else []
    result["files"] = files
    if not isinstance(result.get("diff_lines"), list):
        result["diff_lines"] = files
    if not isinstance(result.get("stats"), dict):
        stats = _diff_stats(files)
        stats["findings"] = len(result.get("findings") or [])
        result["stats"] = stats
    if not isinstance(result.get("test_result"), dict):
        tests = result.get("tests") if isinstance(result.get("tests"), dict) else {}
        result["test_result"] = {
            "status": tests.get("status", "not_run"),
            "summary": tests.get("summary", ""),
        }
    if isinstance(result.get("trace"), list):
        result["trace"] = [
            {
                "agent": e.get("agent", ""),
                "tool": e.get("tool", ""),
                "duration_ms": e.get("duration_ms", 0),
                "summary": e.get("summary", ""),
                "status": e.get("status", "done"),
                "recheck": bool(e.get("recheck", False)),
            }
            for e in result["trace"]
            if isinstance(e, dict)
        ]
    result.setdefault("recorded_at", None)
    return result


def build_result(state: GitState) -> dict:
    files = parse_diff_lines(state.diff_text)
    findings = [
        {
            "agent": f.agent,
            "file": f.file,
            "line": f.line,
            "issue": f.message,
            "severity": f.severity if f.severity in ("high", "medium", "low") else "medium",
            "confidence": round(float(f.confidence), 2),
            "rechecked": bool(f.rechecked),
            "source": f.source,
        }
        for f in state.findings
    ]
    trace = [_trace_to_api(event) for event in state.trace]
    tests = {
        "status": state.tests.status,
        "summary": state.tests.summary,
        "returncode": state.tests.returncode,
        "output_tail": state.tests.output_tail,
    }
    stats = _diff_stats(files)
    stats["findings"] = len(findings)
    result = {
        "source": state.source,
        "files": files,
        "diff_lines": files,
        "stats": stats,
        "findings": findings,
        "test_result": tests,
        "risk_score": state.risk_score,
        "risk_label": _risk_label(state.risk_score),
        "risk_breakdown": _breakdown_rows(state),
        "trace": trace,
        "tests": tests,
        "warnings": _build_warnings(state, trace),
        "recheck_count": state.recheck_count,
        "report_markdown": state.report,
        "recorded_at": None,
    }
    return _ensure_result_fields(result)


def _load_demo_result() -> dict:
    """Read the recorded demo result. Raises HTTP 503 with a plain message if unusable."""
    try:
        data = json.loads(DEMO_RESULT_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Demo result is not available on this server.") from exc
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("trace"), list)
        or not isinstance(data.get("findings"), list)
        or not isinstance(data.get("files"), list)
    ):
        raise HTTPException(status_code=503, detail="Demo result is not available on this server.")
    result = dict(data)
    result.pop("job_id", None)
    result.pop("status", None)
    return _ensure_result_fields(result)


async def _demo_stream(payload: dict):
    """Replay the recorded demo trace over SSE without running the graph, LLM or pytest."""
    result = _load_demo_result() if payload is None else dict(payload)
    events = [entry for entry in result.get("trace", []) if isinstance(entry, dict)]
    for index, entry in enumerate(events):
        if index > 0:
            await asyncio.sleep(DEMO_REPLAY_DELAY_SECONDS)
        yield _sse("agent", dict(entry))
    yield _sse("result", result)
    yield _sse("done", {"status": "done"})


async def _real_stream(initial: GitState):
    """Run the whole graph inside this request and stream trace events, result, done."""
    started = time.monotonic()
    deadline = started + REQUEST_TIMEOUT_SECONDS
    set_deadline(deadline)
    current = initial
    emitted_count = 0
    direct_done: set[str] = set()

    def _next_chunk(iterator):
        try:
            return next(iterator), False
        except StopIteration:
            return None, True

    try:
        iterator = iter(get_graph().stream(initial, stream_mode="updates"))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AnalysisAbort(TIMEOUT_MESSAGE)
            try:
                chunk, finished = await asyncio.wait_for(
                    asyncio.to_thread(_next_chunk, iterator), timeout=remaining
                )
            except asyncio.TimeoutError:
                raise AnalysisAbort(TIMEOUT_MESSAGE) from None
            if finished:
                break
            for node, payload in (chunk or {}).items():
                if not isinstance(payload, dict):
                    continue
                events, emitted_count, direct_done = _new_trace_events(node, payload, emitted_count, direct_done)
                for event in events:
                    yield _sse("agent", _trace_to_api(event))
                if node == "repo" and payload.get("diff_text"):
                    size = len(str(payload["diff_text"]).encode("utf-8", errors="replace"))
                    if size > MAX_DIFF_BYTES:
                        raise AnalysisAbort("Diff is too large. The limit is 500 KB.")
                if node == "repo" and payload.get("errors"):
                    clean = "; ".join(str(err).replace("repo: ", "", 1) for err in payload["errors"])
                    raise AnalysisAbort(clean)
                allowed = {k: v for k, v in payload.items() if k in GitState.model_fields}
                current = current.model_copy(update=allowed)
            if time.monotonic() >= deadline:
                raise AnalysisAbort(TIMEOUT_MESSAGE)
        if time.monotonic() >= deadline:
            raise AnalysisAbort(TIMEOUT_MESSAGE)
        state = GitState.model_validate(current)
        if state.errors:
            clean = "; ".join(str(err).replace("repo: ", "", 1) for err in state.errors)
            raise AnalysisAbort(clean)
        yield _sse("result", build_result(state))
        yield _sse("done", {"status": "done"})
    except AnalysisAbort as exc:
        yield _sse("error", {"message": str(exc)})
    except Exception as exc:  # never leak internals or secrets
        yield _sse("error", {"message": f"Unexpected error while running the analysis ({type(exc).__name__})."})
    finally:
        set_deadline(None)


# --------------------------------------------------------------------------- #
# Request validation and endpoints
# --------------------------------------------------------------------------- #

def _valid_pr_url(value: str) -> str | None:
    url = value.strip()
    match = PR_URL_RE.match(url)
    if not match:
        return None
    owner, repo = match.group(1), match.group(2)
    if owner in {".", ".."} or repo in {".", ".."} or ".." in owner or ".." in repo:
        return None
    return url


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.post("/api/analyze")
async def create_analysis(request: Request) -> StreamingResponse:
    content_type = (request.headers.get("content-type") or "").lower()
    initial: GitState | None = None
    demo_payload: dict | None = None

    if content_type.startswith("application/json"):
        body = await request.body()
        if len(body) > MAX_JSON_BYTES:
            raise HTTPException(status_code=413, detail="Request body is too large.")
        try:
            data: Any = json.loads(body.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=400, detail="Request body must be valid JSON.")
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        demo = data.get("demo")
        pr_value = data.get("pr_url")
        if demo is True and pr_value:
            raise HTTPException(status_code=400, detail="Send either demo or pr_url, not both.")
        if demo is True:
            demo_payload = _load_demo_result()
        elif isinstance(pr_value, str):
            url = _valid_pr_url(pr_value)
            if not url:
                raise HTTPException(
                    status_code=400,
                    detail="Only GitHub pull request URLs are accepted (https://github.com/{owner}/{repo}/pull/{number}).",
                )
            initial = GitState(pr_url=url, run_tests=False, source=url)
        else:
            raise HTTPException(
                status_code=400,
                detail='Send {"pr_url": "https://github.com/owner/repo/pull/123"}, {"demo": true}, or upload a .diff file.',
            )
    elif content_type.startswith("multipart/form-data"):
        try:
            form = await request.form()
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Could not read the uploaded form data. Upload one .diff file of 500 KB or less.",
            )
        upload = form.get("file")
        if not isinstance(upload, StarletteUploadFile):
            upload = next((v for v in form.values() if isinstance(v, StarletteUploadFile)), None)
        if upload is None:
            raise HTTPException(status_code=400, detail="Upload a .diff file in the form field named file.")
        filename = Path(upload.filename or "upload.diff").name
        if not filename.lower().endswith(".diff"):
            raise HTTPException(status_code=400, detail="Only .diff files are accepted.")
        data = await upload.read(MAX_DIFF_BYTES + 1)
        if len(data) > MAX_DIFF_BYTES:
            raise HTTPException(status_code=413, detail="Diff is too large. The limit is 500 KB.")
        if not data.strip():
            raise HTTPException(status_code=400, detail="The uploaded diff is empty.")
        text = data.decode("utf-8", errors="replace")
        if "diff --git " not in text:
            raise HTTPException(status_code=400, detail="The uploaded file is not a git unified diff (no 'diff --git' header).")
        EMPTY_SCAN_ROOT.mkdir(parents=True, exist_ok=True)
        initial = GitState(
            diff_text=text, target_root=str(EMPTY_SCAN_ROOT),
            run_tests=False, source=f"uploaded file: {filename}",
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="Send application/json or multipart/form-data with a .diff file.",
        )

    ip = _client_ip(request)
    allowed, retry_after = _check_rate_limit(ip)
    if not allowed:
        raise _rate_limit_error(retry_after)

    stream = _demo_stream(demo_payload) if demo_payload is not None else _real_stream(initial)
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.get("/")
def index() -> FileResponse:
    path = PUBLIC_DIR / "index.html"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Frontend not found.")
    return FileResponse(path, media_type="text/html; charset=utf-8")


# Local dev: serve public/index.html, public/style.css and public/app.js from public/.
# On Vercel the same folder is served statically at the site root.
if PUBLIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")
