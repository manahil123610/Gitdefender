"""Gitdefender HTTP API and static frontend server (FastAPI).

Run with: venv\\Scripts\\python.exe -m uvicorn api:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import UploadFile as StarletteUploadFile

BASE_DIR = Path(__file__).resolve().parent
# Host environment variables take precedence; .env only fills in what is missing.
load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

from graph import get_graph  # noqa: E402
from runtime_paths import cache_dir  # noqa: E402
from state import GitState, TraceEvent  # noqa: E402

STATIC_DIR = BASE_DIR / "static"
DEMO_RESULT_PATH = BASE_DIR / "demo_result.json"
# Delay between replayed trace events so the live trace still animates.
DEMO_REPLAY_DELAY_SECONDS = 0.4
# Writable cache lives under /tmp in a container, the local .cache folder otherwise.
EMPTY_SCAN_ROOT = cache_dir() / "upload_scan_empty"

MAX_DIFF_BYTES = 500 * 1024
MAX_JSON_BYTES = 16 * 1024
JOB_TIMEOUT_SECONDS = 300.0
RATE_LIMIT = 5
RATE_WINDOW_SECONDS = 3600.0
MAX_JOBS_KEPT = 200

PR_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?$")
DIFF_HEADER_RE = re.compile(r"^diff --git a/(.*?) b/(.*?)\s*$")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")

LLM_WARNING = "Language model unavailable: showing static analysis only."
NOT_RUN_SUMMARY = "not run: submitted code is never executed on this server"

app = FastAPI(title="Gitdefender", docs_url=None, redoc_url=None, openapi_url=None)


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
# Rate limiting (in memory, per client IP)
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
# Jobs and background execution
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    id: str
    kind: str
    source: str
    status: str = "queued"
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    closed: bool = False
    messages: list[tuple[str, dict]] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    condition: threading.Condition = field(default_factory=threading.Condition)
    done_flag: threading.Event = field(default_factory=threading.Event)


class JobAbort(Exception):
    """Raised inside a worker to fail the job with a plain message."""


_jobs_lock = threading.Lock()
_jobs: dict[str, Job] = {}


def _prune_jobs() -> None:
    cutoff = time.time() - 3600
    with _jobs_lock:
        old = [jid for jid, job in _jobs.items() if job.closed and (job.finished or 0) < cutoff]
        for jid in old:
            _jobs.pop(jid, None)
        if len(_jobs) > MAX_JOBS_KEPT:
            done = sorted((j for j in _jobs.values() if j.closed), key=lambda j: j.finished or 0)
            for job in done[: len(_jobs) - MAX_JOBS_KEPT]:
                _jobs.pop(job.id, None)


def _get_job(job_id: str) -> Job | None:
    with _jobs_lock:
        return _jobs.get(job_id)


def _push(job: Job, event_name: str, data: dict) -> None:
    with job.condition:
        job.messages.append((event_name, data))
        job.condition.notify_all()


def _finalize(job: Job, result: dict | None = None, error: str | None = None) -> bool:
    """Close a job once. Returns False if it was already closed (for example by the timeout)."""
    with job.condition:
        if job.closed:
            return False
        job.closed = True
        job.done_flag.set()
        job.finished = time.time()
        if error is not None:
            job.status = "error"
            job.error = error
            job.messages.append(("done", {"job_id": job.id, "status": "error", "error": error}))
        else:
            job.status = "done"
            job.result = result
            job.warnings = list((result or {}).get("warnings") or [])
            job.messages.append(("done", {"job_id": job.id, "status": "done"}))
        job.condition.notify_all()
        return True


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


def build_result(job: Job, state: GitState) -> dict:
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
    return {
        "job_id": job.id,
        "status": "done",
        "source": state.source or job.source,
        "files": files,
        "findings": findings,
        "risk_score": state.risk_score,
        "risk_label": _risk_label(state.risk_score),
        "risk_breakdown": _breakdown_rows(state),
        "trace": trace,
        "tests": {"status": state.tests.status, "summary": state.tests.summary},
        "report_markdown": state.report,
        "warnings": _build_warnings(state, trace),
        "recheck_count": state.recheck_count,
    }


def _run_job(job: Job, initial: GitState) -> None:
    job.status = "running"
    job.started = time.time()
    current = initial
    emitted_count = 0
    direct_done: set[str] = set()
    try:
        for chunk in get_graph().stream(initial, stream_mode="updates"):
            if job.closed:
                return  # timed out or cancelled; stop consuming the graph
            if job.started and time.time() - job.started > JOB_TIMEOUT_SECONDS:
                raise JobAbort("Analysis timed out after 5 minutes.")
            for node, payload in (chunk or {}).items():
                if not isinstance(payload, dict):
                    continue
                events, emitted_count, direct_done = _new_trace_events(node, payload, emitted_count, direct_done)
                for event in events:
                    _push(job, "agent", _trace_to_api(event))
                if node == "repo" and payload.get("diff_text"):
                    size = len(str(payload["diff_text"]).encode("utf-8", errors="replace"))
                    if size > MAX_DIFF_BYTES:
                        raise JobAbort("Diff is too large. The limit is 500 KB.")
                allowed = {k: v for k, v in payload.items() if k in GitState.model_fields}
                current = current.model_copy(update=allowed)
        state = GitState.model_validate(current)
        if state.errors:
            clean = "; ".join(err.replace("repo: ", "", 1) for err in state.errors)
            _finalize(job, error=clean)
            return
        _finalize(job, result=build_result(job, state))
    except JobAbort as exc:
        _finalize(job, error=str(exc))
    except Exception as exc:  # never leak internals or secrets
        _finalize(job, error=f"Unexpected error while running the analysis ({type(exc).__name__}).")


def _start_job(kind: str, source: str, initial: GitState) -> Job:
    _prune_jobs()
    job = Job(id=uuid.uuid4().hex[:16], kind=kind, source=source)
    with _jobs_lock:
        _jobs[job.id] = job
    threading.Thread(target=_run_job, args=(job, initial), daemon=True, name=f"job-{job.id}").start()

    def watchdog() -> None:
        if not job.done_flag.wait(JOB_TIMEOUT_SECONDS):
            _finalize(job, error="Analysis timed out after 5 minutes.")

    threading.Thread(target=watchdog, daemon=True, name=f"watchdog-{job.id}").start()
    return job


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
    return data


def _run_demo_replay(job: Job, payload: dict) -> None:
    """Replay the recorded demo trace over SSE without running the graph, LLM or pytest."""
    job.status = "running"
    job.started = time.time()
    try:
        events = [entry for entry in payload.get("trace", []) if isinstance(entry, dict)]
        for index, entry in enumerate(events):
            if job.closed:
                return
            if index > 0:
                time.sleep(DEMO_REPLAY_DELAY_SECONDS)
            _push(job, "agent", dict(entry))
        if job.closed:
            return
        result = dict(payload)
        result["job_id"] = job.id
        result["status"] = "done"
        _finalize(job, result=result)
    except Exception:
        _finalize(job, error="Unexpected error while replaying the demo result.")


def _start_demo_replay(payload: dict) -> Job:
    _prune_jobs()
    source = str(payload.get("source") or "demo: recorded run")
    job = Job(id=uuid.uuid4().hex[:16], kind="demo", source=source)
    with _jobs_lock:
        _jobs[job.id] = job
    threading.Thread(target=_run_demo_replay, args=(job, payload), daemon=True, name=f"job-{job.id}").start()
    return job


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
async def create_analysis(request: Request) -> JSONResponse:
    content_type = (request.headers.get("content-type") or "").lower()
    kind = ""
    source = ""
    initial: GitState | None = None
    demo_payload: dict | None = None
    filename = ""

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
            kind, source = "demo", "demo: recorded run"
            demo_payload = _load_demo_result()
        elif isinstance(pr_value, str):
            url = _valid_pr_url(pr_value)
            if not url:
                raise HTTPException(
                    status_code=400,
                    detail="Only GitHub pull request URLs are accepted (https://github.com/{owner}/{repo}/pull/{number}).",
                )
            kind, source = "pr", url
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
        kind, source = "upload", f"uploaded file: {filename}"
        initial = GitState(
            diff_text=text, target_root=str(EMPTY_SCAN_ROOT),
            run_tests=False, source=source,
        )
    else:
        raise HTTPException(
            status_code=415,
            detail="Send application/json or multipart/form-data with a .diff file.",
        )

    ip = _client_ip(request)
    allowed, retry_after = _check_rate_limit(ip)
    if not allowed:
        raise _rate_limit_error(retry_after)

    if demo_payload is not None:
        job = _start_demo_replay(demo_payload)
    else:
        assert initial is not None
        job = _start_job(kind, source, initial)
    return JSONResponse({"job_id": job.id}, status_code=202)


@app.get("/api/jobs/{job_id}/events")
def job_events(job_id: str, request: Request) -> StreamingResponse:
    job = _get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    try:
        resume_from = max(0, int(request.headers.get("last-event-id") or "0"))
    except ValueError:
        resume_from = 0

    def stream():
        index = min(resume_from, len(job.messages))
        while True:
            with job.condition:
                while index >= len(job.messages) and not job.closed:
                    job.condition.wait(timeout=15)
                pending = job.messages[index:]
                start = index
                index += len(pending)
                closed = job.closed
            if not pending and not closed:
                yield ": keep-alive\n\n"
                continue
            for offset, (event_name, data) in enumerate(pending):
                yield (
                    f"id: {start + offset + 1}\n"
                    f"event: {event_name}\n"
                    f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                )
                if event_name == "done":
                    return
            if closed and not pending:
                data = {"job_id": job.id, "status": job.status, "error": job.error}
                yield f"event: done\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.get("/api/jobs/{job_id}")
def job_result(job_id: str) -> JSONResponse:
    job = _get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    with job.condition:
        if not job.closed:
            raise HTTPException(status_code=409, detail="Job is not finished yet.")
        if job.status == "error":
            return JSONResponse({"job_id": job.id, "status": "error", "error": job.error, "warnings": job.warnings})
        return JSONResponse(job.result)


@app.get("/api/jobs/{job_id}/report.md")
def job_report(job_id: str) -> Response:
    job = _get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    with job.condition:
        if not job.closed:
            raise HTTPException(status_code=409, detail="Job is not finished yet.")
        if job.status == "error" or not job.result:
            raise HTTPException(status_code=409, detail="Job failed; no report is available.")
        markdown = job.result.get("report_markdown", "")
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="gitdefender-{job.id}.md"'},
    )


@app.get("/")
def index() -> Response:
    path = STATIC_DIR / "index.html"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Frontend not found.")
    return FileResponse(path, media_type="text/html; charset=utf-8")


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
