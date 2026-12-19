"""Risk agent: score 0 to 100 with a breakdown; routes low-confidence findings back to security."""
from __future__ import annotations

import re
import time

from state import GitState, RiskBreakdown, TraceEvent

SEVERITY_POINTS = {"high": 30, "medium": 12, "low": 4}
SEVERITY_CAP = 45
SENSITIVE_POINTS = 20
NO_TESTS_POINTS = 15
SENSITIVE_RE = re.compile(
    r"auth|login|logout|session|oauth|password|passwd|secret|token|credential|payment|billing|charge|checkout|invoice|wallet",
    re.IGNORECASE,
)
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|spec|specs)(/|$)|(^|/)test_[^/]*$|_test\.[^/]+$|\.(test|spec)\.[^/]+$",
    re.IGNORECASE,
)
RECHECK_CONFIDENCE = 0.6
MAX_RECHECKS = 1


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def diff_size_points(total_lines: int) -> int:
    if total_lines <= 0:
        return 0
    if total_lines <= 20:
        return 3
    if total_lines <= 100:
        return 6
    if total_lines <= 300:
        return 10
    return 15


def compute_breakdown(state: GitState) -> RiskBreakdown:
    details: list[str] = []

    counts = {"high": 0, "medium": 0, "low": 0}
    for finding in state.findings:
        counts[finding.severity if finding.severity in counts else "medium"] += 1
    raw_severity = sum(SEVERITY_POINTS[key] * counts[key] for key in counts)
    severity_points = min(SEVERITY_CAP, raw_severity)
    if state.findings:
        parts = ", ".join(f"{counts[key]} {key}" for key in ("high", "medium", "low") if counts[key])
        details.append(f"Findings severity: {severity_points} points ({parts})")
    else:
        details.append("Findings severity: 0 points (no findings)")

    matched_files = sorted({c.path for c in state.changed_files if not c.binary and SENSITIVE_RE.search(c.path)})
    sensitive_points = SENSITIVE_POINTS if matched_files else 0
    if matched_files:
        details.append(f"Auth or payment files touched: {sensitive_points} points ({', '.join(matched_files)})")
    else:
        details.append("Auth or payment files touched: 0 points (none)")

    test_files = sorted({c.path for c in state.changed_files if not c.binary and TEST_PATH_RE.search(c.path)})
    no_tests_points = 0 if test_files else NO_TESTS_POINTS
    if test_files:
        details.append(f"No tests changed: 0 points (tests changed: {', '.join(test_files)})")
    else:
        details.append(f"No tests changed: {no_tests_points} points")

    added = sum(c.added_lines for c in state.changed_files)
    removed = sum(c.removed_lines for c in state.changed_files)
    size_points = diff_size_points(added + removed)
    details.append(f"Diff size: {added} added, {removed} removed: {size_points} points")

    total = min(100, severity_points + sensitive_points + no_tests_points + size_points)
    return RiskBreakdown(
        total=total,
        severity_points=severity_points,
        sensitive_files_points=sensitive_points,
        no_tests_points=no_tests_points,
        diff_size_points=size_points,
        details=details,
    )


def _location(finding) -> str:
    return f"{finding.file}:{finding.line}" if finding.line else finding.file


def risk_node(state: GitState | dict) -> dict:
    state = _as_state(state)
    started = time.perf_counter()
    breakdown = compute_breakdown(state)
    duration = round(time.perf_counter() - started, 3)
    score_event = TraceEvent(
        agent="risk",
        tool="scoring",
        duration=duration,
        summary=f"Risk score {breakdown.total}/100",
    )
    events = [score_event]

    low = [f for f in state.findings if f.confidence < RECHECK_CONFIDENCE]
    recheck_count = state.recheck_count
    if low and state.recheck_count < MAX_RECHECKS:
        recheck_count = state.recheck_count + 1
        next_step = "security"
        where = ", ".join(f"{f.agent} at {_location(f)} ({f.confidence:.2f})" for f in low)
        summary = (
            f"{len(low)} finding(s) below {RECHECK_CONFIDENCE} confidence: {where}; "
            f"sending back to security (recheck {recheck_count} of {MAX_RECHECKS})"
        )
        events.append(TraceEvent(agent="risk", tool="feedback", duration=duration, summary=summary))
    else:
        next_step = "report"
        if low:
            summary = (
                f"{len(low)} finding(s) still below {RECHECK_CONFIDENCE} confidence after "
                f"{state.recheck_count} recheck(s); continuing to report"
            )
            events.append(TraceEvent(agent="risk", tool="feedback", duration=duration, summary=summary))

    return {
        "risk_score": breakdown.total,
        "risk_breakdown": breakdown,
        "recheck_count": recheck_count,
        "next_step": next_step,
        "trace": state.trace + events,
    }
