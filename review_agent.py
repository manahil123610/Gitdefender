"""Review agent: the LLM reviews the diff and returns findings as JSON."""
from __future__ import annotations

import time

import llm
from state import Finding, GitState, TraceEvent

MAX_DIFF_CHARS = 20000

SYSTEM = (
    "You are the review agent in a static pull request risk analysis tool. "
    "Review only the added lines in the diff for defects and risks: injection, hardcoded secrets, "
    "authentication or authorization flaws, unsafe deserialization, path traversal, missing input "
    "validation, and clear logic errors. Do not report style issues. "
    "Return JSON only, no prose, in this exact shape: "
    '{"findings": [{"file": "path/from/diff", "line": 42, "severity": "high|medium|low", '
    '"message": "one plain sentence describing the problem", "confidence": 0.0}]} '
    "line must be a line number in the new file shown in the diff. confidence is between 0 and 1. "
    'If there are no issues return {"findings": []}.'
)


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def _normalize_severity(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in {"high", "medium", "low"} else "medium"


def _confidence(value: object, default: float = 0.5) -> float:
    try:
        return round(max(0.0, min(1.0, float(value))), 2)
    except (TypeError, ValueError):
        return default


def _to_findings(payload: object) -> list[Finding]:
    items = payload.get("findings") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise llm.LLMError("review response has no findings list")
    findings: list[Finding] = []
    for item in items[:30]:
        if not isinstance(item, dict):
            continue
        file_name = str(item.get("file") or "").strip().lstrip("./")
        message = str(item.get("message") or "").strip()
        if not file_name or not message:
            continue
        try:
            line = max(0, int(item.get("line") or 0))
        except (TypeError, ValueError):
            line = 0
        findings.append(
            Finding(
                agent="review",
                file=file_name,
                line=line,
                severity=_normalize_severity(item.get("severity")),
                message=message,
                confidence=_confidence(item.get("confidence")),
                source="llm",
            )
        )
    return findings


def review_node(state: GitState | dict) -> dict:
    state = _as_state(state)
    started = time.perf_counter()
    diff_text = state.diff_text or ""
    if not diff_text.strip():
        event = TraceEvent(agent="review", tool="llm", duration=round(time.perf_counter() - started, 3),
                           summary="skipped: no diff text")
        return {"review_findings": [], "review_event": event}

    excerpt = diff_text[:MAX_DIFF_CHARS]
    if len(diff_text) > MAX_DIFF_CHARS:
        excerpt += f"\n[diff truncated: {len(diff_text) - MAX_DIFF_CHARS} characters omitted]"
    prompt = f"Review this pull request diff.\n\n{excerpt}"
    try:
        payload = llm.chat_json(prompt, system=SYSTEM)
        new_findings = _to_findings(payload)
        summary = f"{len(new_findings)} finding(s) from diff review"
        tool = "llm"
    except Exception as exc:
        new_findings = []
        tool = "llm-fallback"
        summary = f"LLM unavailable ({str(exc)[:140]}); review skipped, no findings added"
    duration = round(time.perf_counter() - started, 3)
    event = TraceEvent(agent="review", tool=tool, duration=duration, summary=summary)
    return {
        "review_findings": new_findings,
        "review_event": event,
    }
