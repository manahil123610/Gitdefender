"""Testing agent: run pytest in the target folder with a 60 second timeout."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from runtime_paths import remaining_time, temp_dir
from state import GitState, TestResult, TraceEvent

TIMEOUT_SECONDS = 60
SUBMITTED_CODE_NOT_RUN = "not run: submitted code is never executed on this server"


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def _summarize(output: str, returncode: int | None, timed_out: bool) -> str:
    if timed_out:
        return f"pytest timed out after {TIMEOUT_SECONDS} seconds"
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    if returncode == 0:
        return last or "pytest passed"
    if returncode == 5:
        return "no tests collected (pytest exit code 5)"
    if last:
        return f"pytest failed (exit code {returncode}): {last[:200]}"
    return f"pytest failed (exit code {returncode})"


def testing_node(state: GitState | dict) -> dict:
    state = _as_state(state)
    started = time.perf_counter()
    if not state.run_tests:
        result = TestResult(status="not_run", summary=SUBMITTED_CODE_NOT_RUN)
        event = TraceEvent(agent="testing", tool="pytest", duration=round(time.perf_counter() - started, 3),
                           summary=SUBMITTED_CODE_NOT_RUN)
        return {"tests": result, "testing_event": event}
    root = Path(state.target_root) if state.target_root else None
    if root is None or not root.is_dir():
        reason = "skipped: target folder is not available" if root is None else f"skipped: target folder not found ({root})"
        result = TestResult(status="not_run", summary=reason)
        event = TraceEvent(agent="testing", tool="pytest", duration=round(time.perf_counter() - started, 3),
                           summary=reason)
        return {"tests": result, "testing_event": event}

    timed_out = False
    output = ""
    returncode: int | None = None
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = temp_dir()
    timeout = TIMEOUT_SECONDS
    left = remaining_time()
    if left is not None:
        if left <= 0:
            timeout = 0.1
        else:
            timeout = max(0.1, min(timeout, left))
    try:
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        returncode = completed.returncode
        output = (completed.stdout or "") + ("\n" + completed.stderr if completed.stderr else "")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        raw = exc.stdout or ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        output = raw
    except Exception as exc:
        output = f"{type(exc).__name__}: {exc}"

    summary = _summarize(output, returncode, timed_out)
    if timed_out:
        status = "timeout"
    elif returncode == 0:
        status = "passed"
    elif returncode == 5:
        status = "no_tests"
    elif returncode is None:
        status = "error"
    else:
        status = "failed"
    tail = "\n".join(output.strip().splitlines()[-15:])
    result = TestResult(status=status, returncode=returncode, summary=summary, output_tail=tail)
    event = TraceEvent(agent="testing", tool="pytest", duration=round(time.perf_counter() - started, 3),
                       summary=summary)
    return {"tests": result, "testing_event": event}
