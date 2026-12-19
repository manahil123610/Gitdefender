"""Testing agent: runs pytest ONLY for the built-in demo. Submitted code is never executed."""
import os
import subprocess
import sys
from pathlib import Path

from agent_base import traced

DEMO = Path(__file__).resolve().parent / "demo_repo"
SKIPPED = "not run: submitted code is never executed on this server"


@traced("Testing agent", "pytest")
def run(state):
    if not state.demo:
        return {"test_result": {"status": "skipped", "detail": SKIPPED}}, SKIPPED, "skipped"
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
                           cwd=DEMO, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    except subprocess.TimeoutExpired:
        return {"test_result": {"status": "timeout", "detail": "pytest exceeded 60 s"}}, "tests timed out after 60 s", "error"
    tail = (p.stdout.strip().splitlines() or ["no output"])[-1]
    status = "passed" if p.returncode == 0 else "failed"
    return {"test_result": {"status": status, "detail": tail}}, f"{status}: {tail}", "ok" if status == "passed" else "error"
