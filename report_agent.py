"""Reporting agent: Markdown report."""
from agent_base import traced
from state import dedupe


def build_report(state) -> str:
    findings = dedupe(state.findings)
    out = [f"# Gitdefender report", "", f"Source: {state.source or 'uploaded diff'}",
           f"Risk: **{state.risk_score}/100 ({state.risk_label})**", ""]
    out += ["## Score breakdown", "", "| Factor | Points | Note |", "|---|---|---|"]
    out += [f"| {b['factor']} | {b['points']}/{b['max']} | {b['note']} |" for b in state.risk_breakdown]
    out += ["", f"## Findings ({len(findings)})", ""]
    if not findings:
        out.append("No findings.")
    for f in findings:
        tag = ", re-checked" if f.rechecked else ""
        out.append(f"- **{f.severity.upper()}** `{f.file}:{f.line}` {f.issue} "
                   f"({f.agent}, confidence {f.confidence:.2f}{tag})")
    tr = state.test_result
    out += ["", "## Tests", "", f"{tr.get('status', 'not run')}: {tr.get('detail', '')}", "", "## Agent trace", ""]
    out += [f"- {e['agent']} [{e['tool']}] {e['duration_ms']} ms: {e['summary']}" for e in state.trace]
    warn = sorted(set(state.warnings))
    if warn:
        out += ["", "## Warnings", ""] + [f"- {w}" for w in warn]
    return "\n".join(out) + "\n"


@traced("Reporting agent", "markdown")
def run(state):
    return {"report": build_report(state)}, "report written"
