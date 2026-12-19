"""Security agent: run bandit on changed files, then have the LLM label each hit."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import llm
from runtime_paths import remaining_time, temp_dir
from state import FileChange, Finding, GitState, TraceEvent

# Bandit test ids that are frequently hardening warnings rather than clear defects.
# On the first pass a "real" label for these is capped below the 0.6 recheck threshold.
AMBIGUOUS_TESTS = {"B101", "B110", "B112", "B311"}
AMBIGUOUS_CAP = 0.55
BANDIT_TIMEOUT = 120

LABEL_SYSTEM = (
    "You are the security agent in a static pull request risk analysis tool. "
    "You receive bandit static analysis hits from changed files plus the diff. For each hit decide whether "
    "it is a real security problem or a false positive. "
    'Return JSON only: {"labels": [{"index": 0, "verdict": "real" or "false_positive", '
    '"confidence": 0.0, "message": "one plain sentence"}]} with exactly one entry per hit. '
    "confidence is between 0 and 1. Only label a hit real if it is an actual security weakness; "
    "style or hardening warnings with no clear attack path are false positives. "
    "Hits with test id B101 (assert), B110/B112 (try/except pass/continue) or B311 (random module) are "
    "ambiguous: when they are real but minor, label them real with confidence at most 0.55."
)

RECHECK_SYSTEM = (
    "You are the security agent rechecking low-confidence findings from a pull request analysis. "
    "For each finding decide whether it should be kept or dropped, and give a final confidence between 0 and 1. "
    'Return JSON only: {"rechecks": [{"index": 0, "keep": true, "severity": "high|medium|low", '
    '"confidence": 0.0, "message": "one plain sentence"}]} with exactly one entry per finding.'
)


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def _clamp(value: object, default: float = 0.5, cap: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    number = max(0.0, min(1.0, number))
    if cap is not None:
        number = min(number, cap)
    return round(number, 2)


def _severity(value: object, default: str = "medium") -> str:
    text = str(value or "").strip().lower()
    return text if text in {"high", "medium", "low"} else default


def _location(finding: Finding) -> str:
    return f"{finding.file}:{finding.line}" if finding.line else finding.file


def _run_bandit(target_root: Path, changes: list[FileChange]) -> tuple[list[dict], list[str]]:
    """Run bandit on changed files that exist under target_root. Returns (hits, notes)."""
    notes: list[str] = []
    to_scan: list[str] = []
    root = target_root.resolve()
    for change in changes:
        if change.binary:
            continue
        if change.status == "removed":
            notes.append(f"{change.path}: removed, not scanned")
            continue
        candidate = (root / change.path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            notes.append(f"{change.path}: outside target folder, skipped")
            continue
        if candidate.is_file():
            to_scan.append(change.path)
        else:
            notes.append(f"{change.path}: not found locally, skipped")
    if not to_scan:
        return [], notes

    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = temp_dir()
    timeout = BANDIT_TIMEOUT
    left = remaining_time()
    if left is not None:
        if left <= 0:
            return [], notes + ["bandit skipped: analysis timeout reached"]
        timeout = max(0.1, min(timeout, left))
    try:
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "bandit", "-f", "json", "-q", *to_scan],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return [], notes + [f"bandit timed out after {BANDIT_TIMEOUT} seconds"]
    except Exception as exc:
        return [], notes + [f"bandit failed: {type(exc).__name__}: {exc}"]

    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        return [], notes + [f"bandit output could not be parsed (exit code {completed.returncode})"]

    hits: list[dict] = []
    for raw in payload.get("results", []) or []:
        filename = str(raw.get("filename") or "")
        try:
            rel = Path(filename)
            if rel.is_absolute():
                rel = rel.resolve().relative_to(root)
            filename = rel.as_posix()
        except Exception:
            filename = filename.replace("\\", "/")
        hits.append(
            {
                "file": filename.lstrip("./"),
                "line": int(raw.get("line_number") or 0),
                "test_id": str(raw.get("test_id") or ""),
                "test_name": str(raw.get("test_name") or ""),
                "severity": _severity(raw.get("issue_severity")),
                "bandit_confidence": str(raw.get("issue_confidence") or "").lower(),
                "issue": str(raw.get("issue_text") or "").strip(),
                "code": str(raw.get("code") or "").strip(),
            }
        )
    for error in payload.get("errors", []) or []:
        notes.append(f"bandit error: {str(error.get('reason') or error)[:120]}")
    return hits, notes


def _hit_findings(hits: list[dict], labels: dict[int, dict] | None) -> tuple[list[Finding], int]:
    """Convert bandit hits to findings. labels=None means bandit-only fallback."""
    findings: list[Finding] = []
    false_positives = 0
    for index, hit in enumerate(hits):
        issue = hit["issue"].rstrip(".").strip()
        base_message = f"{hit['test_id']} {hit['test_name']}: {issue}" if issue else f"{hit['test_id']} {hit['test_name']}"
        if labels is None:
            confidence = 0.5
            message = base_message
            source = "bandit"
        else:
            label = labels.get(index) or {}
            verdict = str(label.get("verdict") or "").strip().lower()
            if verdict == "false_positive":
                false_positives += 1
                continue
            extra = str(label.get("message") or "").strip()
            message = f"{base_message}. {extra}" if extra else base_message
            cap = AMBIGUOUS_CAP if (hit["test_id"] in AMBIGUOUS_TESTS and verdict == "real") else None
            confidence = _clamp(label.get("confidence"), cap=cap) if verdict == "real" else 0.5
            source = "bandit+llm" if verdict == "real" else "bandit+llm(unlabeled)"
        findings.append(
            Finding(
                agent="security",
                file=hit["file"],
                line=hit["line"],
                severity=hit["severity"],
                message=message,
                confidence=confidence,
                source=source,
            )
        )
    return findings, false_positives


def _label_hits(hits: list[dict], diff_text: str) -> dict[int, dict]:
    compact = [
        {
            "index": i,
            "file": h["file"],
            "line": h["line"],
            "test_id": h["test_id"],
            "test_name": h["test_name"],
            "severity": h["severity"],
            "bandit_confidence": h["bandit_confidence"],
            "issue": h["issue"],
            "code": h["code"][:300],
        }
        for i, h in enumerate(hits)
    ]
    prompt = (
        "Label each bandit hit.\n\nBandit hits:\n"
        + json.dumps(compact, ensure_ascii=False)
        + "\n\nDiff (may be truncated):\n"
        + diff_text[:12000]
    )
    payload = llm.chat_json(prompt, system=LABEL_SYSTEM)
    items = payload.get("labels") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise llm.LLMError("security response has no labels list")
    labels: dict[int, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            labels[int(item.get("index"))] = item
        except (TypeError, ValueError):
            continue
    return labels


def _recheck(state: GitState, started: float) -> dict:
    low_indices = [i for i, f in enumerate(state.findings) if f.confidence < 0.6]
    if not low_indices:
        event = TraceEvent(agent="security", tool="llm-recheck", duration=round(time.perf_counter() - started, 3),
                           summary="recheck requested, but no low-confidence findings were found")
        return {"trace": state.trace + [event]}

    compact = [
        {
            "index": i,
            "agent": state.findings[i].agent,
            "file": state.findings[i].file,
            "line": state.findings[i].line,
            "severity": state.findings[i].severity,
            "confidence": state.findings[i].confidence,
            "message": state.findings[i].message,
        }
        for i in low_indices
    ]
    prompt = (
        "Recheck these low-confidence findings against the diff.\n\nFindings:\n"
        + json.dumps(compact, ensure_ascii=False)
        + "\n\nDiff (may be truncated):\n"
        + (state.diff_text or "")[:12000]
    )
    try:
        payload = llm.chat_json(prompt, system=RECHECK_SYSTEM)
        items = payload.get("rechecks") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise llm.LLMError("recheck response has no rechecks list")
        decisions: dict[int, dict] = {}
        for item in items:
            if isinstance(item, dict):
                try:
                    decisions[int(item.get("index"))] = item
                except (TypeError, ValueError):
                    continue
        updated: list[Finding] = []
        dropped = 0
        for i, finding in enumerate(state.findings):
            if i not in low_indices:
                updated.append(finding)
                continue
            decision = decisions.get(i)
            if decision is None:
                updated.append(finding.model_copy(update={"rechecked": True}))
                continue
            if not bool(decision.get("keep", True)):
                dropped += 1
                continue
            message = str(decision.get("message") or "").strip() or finding.message
            updated.append(
                finding.model_copy(
                    update={
                        "severity": _severity(decision.get("severity"), finding.severity),
                        "confidence": _clamp(decision.get("confidence"), default=finding.confidence),
                        "message": message,
                        "rechecked": True,
                        "source": (finding.source + "+recheck") if finding.source else "recheck",
                    }
                )
            )
        summary = f"rechecked {len(low_indices)} low-confidence finding(s): {len(low_indices) - dropped} kept, {dropped} dropped"
        tool = "llm-recheck"
    except Exception as exc:
        updated = [f.model_copy(update={"rechecked": True}) if i in low_indices else f for i, f in enumerate(state.findings)]
        summary = f"recheck failed (LLM unavailable: {str(exc)[:120]}); findings kept unchanged"
        tool = "llm-recheck-fallback"
    event = TraceEvent(agent="security", tool=tool, duration=round(time.perf_counter() - started, 3), summary=summary)
    return {"findings": updated, "trace": state.trace + [event]}


def security_node(state: GitState | dict) -> dict:
    state = _as_state(state)
    started = time.perf_counter()
    # A recheck request arrives with recheck_count already incremented by the risk agent.
    if state.recheck_count >= 1 and any(f.confidence < 0.6 for f in state.findings):
        return _recheck(state, started)

    root = Path(state.target_root) if state.target_root else None
    if root is None or not root.is_dir():
        hits, notes = [], ["target folder is not available, bandit skipped"]
    else:
        try:
            hits, notes = _run_bandit(root, state.changed_files)
        except Exception as exc:  # defensive: bandit must never crash the graph
            hits, notes = [], [f"bandit failed: {type(exc).__name__}: {exc}"]

    note_text = ("; " + "; ".join(notes[:4])) if notes else ""
    if not hits:
        summary = f"0 bandit hits{note_text}" if not notes else f"0 bandit hits ({'; '.join(notes[:3])})"
        event = TraceEvent(agent="security", tool="bandit", duration=round(time.perf_counter() - started, 3),
                           summary=summary)
        return {"security_findings": [], "security_event": event}

    try:
        labels = _label_hits(hits, state.diff_text or "")
        new_findings, false_positives = _hit_findings(hits, labels)
        tool = "bandit+llm"
        summary = f"{len(hits)} bandit hit(s): {len(new_findings)} real, {false_positives} false positive(s){note_text}"
    except Exception as exc:
        new_findings, _ = _hit_findings(hits, None)
        tool = "bandit-fallback"
        summary = (
            f"LLM unavailable ({str(exc)[:120]}); bandit-only results, confidence 0.5 "
            f"for {len(new_findings)} hit(s){note_text}"
        )
    event = TraceEvent(agent="security", tool=tool, duration=round(time.perf_counter() - started, 3), summary=summary)
    return {"security_findings": new_findings, "security_event": event}
