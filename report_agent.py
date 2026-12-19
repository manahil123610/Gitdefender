"""Report agent: render the final Markdown report."""
from __future__ import annotations

import time

from state import GitState, TraceEvent


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def _location(finding) -> str:
    return f"{finding.file}:{finding.line}" if finding.line else finding.file


def _render(state: GitState, trace: list[TraceEvent]) -> str:
    files = state.changed_files
    added = sum(c.added_lines for c in files)
    removed = sum(c.removed_lines for c in files)
    lines: list[str] = ["# Gitdefender report", ""]
    lines.append(f"Source: `{state.source or 'unknown'}`")
    if files:
        lines.append(f"Changed files: {len(files)} ({added} added lines, {removed} removed lines)")
    lines.append("")

    if state.errors:
        lines.append("## Errors")
        lines.extend(f"- {_cell(error)}" for error in state.errors)
        lines.append("")

    lines.append(f"## Risk score: {state.risk_score} / 100")
    lines.append("")
    lines.extend(f"- {detail}" for detail in state.risk_breakdown.details)
    lines.append("")

    lines.append(f"## Findings ({len(state.findings)})")
    lines.append("")
    if state.findings:
        lines.append("| Severity | Agent | Location | Confidence | Finding |")
        lines.append("|---|---|---|---|---|")
        ordered = sorted(state.findings, key=lambda f: ({"high": 0, "medium": 1, "low": 2}.get(f.severity, 3), -f.confidence))
        for finding in ordered:
            message = finding.message + (" (rechecked)" if finding.rechecked else "")
            lines.append(
                f"| {finding.severity} | {finding.agent} | {_cell(_location(finding))} | "
                f"{finding.confidence:.2f} | {_cell(message)} |"
            )
    else:
        lines.append("No findings.")
    lines.append("")

    lines.append("## Changed files")
    lines.append("")
    if files:
        for change in files:
            if change.binary:
                lines.append(f"- `{change.path}`: skipped ({change.skipped_reason or 'binary'})")
                continue
            count = sum(1 for f in state.findings if f.file == change.path)
            suffix = f", {count} finding(s)" if count else ""
            lines.append(
                f"- `{change.path}` ({change.status}, +{change.added_lines} -{change.removed_lines}{suffix})"
            )
        for change in files:
            if change.binary:
                reason = change.skipped_reason or "binary"
                lines.append(f"- `{change.path}` skipped: {reason}")
    else:
        lines.append("No changed files were parsed.")
    lines.append("")

    lines.append("## Tests")
    lines.append("")
    if state.tests.status == "not_run":
        lines.append(state.tests.summary or "Not run.")
    else:
        lines.append(f"Status: {state.tests.status}. {state.tests.summary}")
        if state.tests.output_tail and state.tests.status in {"failed", "error", "timeout"}:
            lines.append("")
            lines.append("```text")
            lines.append(state.tests.output_tail)
            lines.append("```")
    lines.append("")

    lines.append("## Agent trace")
    lines.append("")
    if trace:
        lines.append("| Agent | Tool | Duration (s) | Summary |")
        lines.append("|---|---|---|---|")
        for event in trace:
            lines.append(
                f"| {event.agent} | {_cell(event.tool)} | {event.duration:.3f} | {_cell(event.summary)} |"
            )
    else:
        lines.append("No trace events.")
    lines.append("")

    low_after = [f for f in state.findings if f.confidence < 0.6]
    lines.append("## Notes")
    lines.append("")
    if state.recheck_count:
        lines.append(
            f"- Feedback loop: {state.recheck_count} recheck(s) by the security agent "
            f"(findings below 0.6 confidence are rechecked at most once)."
        )
    else:
        lines.append("- Feedback loop: no finding below 0.6 confidence, no recheck was needed.")
    if low_after:
        lines.append(
            f"- {len(low_after)} finding(s) still have confidence below 0.6 after recheck; "
            "treat them as unconfirmed."
        )
    lines.append("- Scores and confidences come from static analysis and an LLM; verify findings before acting on them.")
    lines.append("")
    return "\n".join(lines)


def report_node(state: GitState | dict) -> dict:
    state = _as_state(state)
    started = time.perf_counter()
    placeholder = TraceEvent(
        agent="report",
        tool="markdown",
        duration=0.0,
        summary=f"Report generated: {len(state.findings)} finding(s), risk score {state.risk_score}/100",
    )
    _render(state, state.trace + [placeholder])
    duration = round(time.perf_counter() - started, 3)
    event = placeholder.model_copy(update={"duration": duration})
    trace = state.trace + [event]
    return {"report": _render(state, trace), "trace": trace}
