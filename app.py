"""Gitdefender Streamlit UI."""
from __future__ import annotations

import html
import time
from pathlib import Path

import streamlit as st

from graph import get_graph
from state import Finding, GitState, TraceEvent

ROOT = Path(__file__).resolve().parent
DEMO_DIFF = ROOT / "demo_repo" / "sample_pr.diff"
AGENT_ORDER = ("repo", "review", "security", "testing", "risk", "report")
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

st.set_page_config(page_title="Gitdefender", layout="wide", initial_sidebar_state="collapsed")

CSS = """
<style>
:root {
  --bg: #f3f3f1; --panel: #ffffff; --ink: #1b1b1b; --muted: #5f5f5a;
  --line: #d5d5cf; --line-soft: #e6e6e1;
  --sev-high: #9e2b25; --sev-medium: #8a5a00; --sev-low: #39566b;
  --sans: "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  --mono: Consolas, "Cascadia Mono", "Courier New", monospace;
}
.stApp { background: var(--bg); color: var(--ink); font-family: var(--sans); }
header[data-testid="stHeader"] { display: none; }
#MainMenu, footer { visibility: hidden; }
.block-container, [data-testid="stMainBlockContainer"] { padding-top: 2rem; padding-bottom: 2.5rem; max-width: 1440px; }
html, body, .stApp p, .stApp label, .stApp span, .stApp div, .stApp button, .stApp input {
  font-family: var(--sans);
}
.stApp code, .stApp pre, .gd-mono { font-family: var(--mono); }

.gd-title { font-size: 1.55rem; font-weight: 700; letter-spacing: 0.01em; color: var(--ink); line-height: 1.2; }
.gd-sub { font-size: 0.86rem; color: var(--muted); margin-top: 0.2rem; margin-bottom: 1.1rem; }

[data-testid="stWidgetLabel"] p { font-size: 0.8rem; font-weight: 600; color: #44443f; letter-spacing: 0.01em; }
[data-testid="stTextInput"] div[data-baseweb="input"] {
  background: var(--panel); border: 1px solid #b8b8b2; border-radius: 2px; box-shadow: none;
}
[data-testid="stTextInput"] div[data-baseweb="input"]:focus-within { border-color: #33332f; box-shadow: none; outline: none; }
[data-testid="stTextInput"] input {
  background: transparent; color: var(--ink); border: none; box-shadow: none;
  font-family: var(--mono); font-size: 0.84rem; padding: 0.45rem 0.6rem;
}
[data-testid="stTextInput"] input::placeholder { color: #8d8d87; }

[data-testid="stFileUploaderDropzone"] {
  background: var(--panel); border: 1px dashed #b8b8b2; border-radius: 2px; padding: 0.45rem 0.7rem; min-height: 0;
}
[data-testid="stFileUploaderDropzone"] svg { display: none; }
[data-testid="stFileUploaderDropzone"] button {
  background: var(--panel); color: var(--ink); border: 1px solid #8b8b85; border-radius: 2px;
  box-shadow: none; font-size: 0.78rem; padding: 0.25rem 0.7rem; min-height: 1.9rem;
}
[data-testid="stFileUploaderDropzone"] button:hover { border-color: #33332f; color: var(--ink); background: #efefec; }
[data-testid="stFileUploaderDropzoneInstructions"] span,
[data-testid="stFileUploaderDropzoneInstructions"] small { color: var(--muted); font-size: 0.76rem; }
[data-testid="stFileUploaderFile"] { color: var(--ink); font-size: 0.8rem; }
[data-testid="stFileUploaderFile"] svg { display: none; }
[data-testid="stFileUploader"] ul { background: transparent; }

.stButton > button {
  background: var(--panel); color: var(--ink); border: 1px solid #77776f; border-radius: 2px;
  box-shadow: none; font-weight: 600; font-size: 0.84rem; padding: 0.42rem 0.8rem; min-height: 2.3rem;
}
.stButton > button:hover { border-color: #1b1b1b; color: var(--ink); background: #ececea; }
.stButton > button:focus, .stButton > button:focus-visible, .stButton > button:active {
  border-color: #1b1b1b; color: var(--ink); box-shadow: none; outline: none;
}
.stButton > button[kind="primary"] { background: #2b2b2b; border-color: #2b2b2b; color: #ffffff; }
.stButton > button[kind="primary"]:hover { background: #161616; border-color: #161616; color: #ffffff; }
.stButton > button[kind="primary"]:focus, .stButton > button[kind="primary"]:focus-visible {
  background: #2b2b2b; border-color: #161616; color: #ffffff; box-shadow: none;
}
.gd-controls-spacer { height: 1.55rem; }

.gd-panel {
  background: var(--panel); border: 1px solid var(--line); border-radius: 2px;
  padding: 0.9rem 1rem 1rem 1rem; margin-bottom: 0.9rem;
}
.gd-panel-title {
  font-size: 0.78rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase;
  color: #44443f; padding-bottom: 0.55rem; margin-bottom: 0.7rem; border-bottom: 1px solid var(--line-soft);
}
.gd-count { font-family: var(--mono); font-weight: 400; color: var(--muted); margin-left: 0.3rem; letter-spacing: 0; }

.gd-file { border-bottom: 1px solid var(--line-soft); padding: 0.55rem 0 0.7rem 0; }
.gd-file:last-child { border-bottom: none; padding-bottom: 0.1rem; }
.gd-file-head { display: flex; justify-content: space-between; align-items: baseline; gap: 0.8rem; flex-wrap: wrap; }
.gd-file-path { font-family: var(--mono); font-size: 0.88rem; font-weight: 700; color: var(--ink); }
.gd-file-meta { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); }
.gd-muted { color: var(--muted); font-size: 0.8rem; }
.gd-none { padding: 0.35rem 0 0.1rem 0; }

.gd-finding { padding: 0.5rem 0 0.3rem 0; }
.gd-finding-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.55rem; }
.gd-badge {
  font-family: var(--mono); font-size: 0.68rem; font-weight: 700; letter-spacing: 0.05em;
  border: 1px solid currentColor; border-radius: 2px; padding: 0.05rem 0.36rem; line-height: 1.35;
}
.sev-high { color: var(--sev-high); }
.sev-medium { color: var(--sev-medium); }
.sev-low { color: var(--sev-low); }
.gd-agent { font-family: var(--mono); font-size: 0.74rem; color: #44443f; }
.gd-loc { font-family: var(--mono); font-size: 0.78rem; font-weight: 700; color: var(--ink); }
.gd-conf { font-family: var(--mono); font-size: 0.74rem; color: var(--muted); }
.gd-tag { font-family: var(--mono); font-size: 0.68rem; color: var(--muted); border: 1px solid var(--line); border-radius: 2px; padding: 0 0.3rem; }
.gd-finding-msg { font-size: 0.85rem; color: #2a2a27; margin-top: 0.28rem; line-height: 1.4; }
.gd-skipped {
  font-family: var(--mono); font-size: 0.74rem; color: var(--muted);
  border-top: 1px solid var(--line-soft); margin-top: 0.5rem; padding-top: 0.55rem;
}

.gd-score { font-size: 0.9rem; color: var(--ink); margin-bottom: 0.55rem; }
.gd-score-num { font-family: var(--mono); font-size: 2rem; font-weight: 700; line-height: 1; margin: 0 0.15rem; }
.gd-score-max { font-family: var(--mono); font-size: 0.85rem; color: var(--muted); }
.gd-breakdown { margin: 0.2rem 0 0 0; padding-left: 1.05rem; }
.gd-breakdown li { font-size: 0.82rem; color: #2a2a27; margin-bottom: 0.22rem; line-height: 1.35; }

.gd-table { width: 100%; border-collapse: collapse; table-layout: fixed; }
.gd-table th {
  text-align: left; font-size: 0.68rem; font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase;
  color: var(--muted); padding: 0.35rem 0.45rem; border-bottom: 1px solid #b8b8b2; background: transparent;
}
.gd-table td { font-size: 0.78rem; color: #2a2a27; padding: 0.4rem 0.45rem; border-bottom: 1px solid var(--line-soft); vertical-align: top; word-break: break-word; }
.gd-table th:nth-child(1), .gd-table td:nth-child(1) { width: 13%; }
.gd-table th:nth-child(2), .gd-table td:nth-child(2) { width: 17%; }
.gd-table th:nth-child(3), .gd-table td:nth-child(3) { width: 13%; }
.gd-num { text-align: right; white-space: nowrap; }
.gd-tests { font-family: var(--mono); font-size: 0.74rem; color: var(--muted); margin-top: 0.6rem; line-height: 1.4; }

.gd-status-row { display: flex; align-items: baseline; gap: 0.7rem; padding: 0.22rem 0; font-size: 0.8rem; line-height: 1.35; }
.gd-status-agent { font-family: var(--mono); font-weight: 700; width: 4.6rem; flex: none; color: var(--ink); }
.gd-status-state { font-family: var(--mono); width: 4.4rem; flex: none; color: var(--muted); }
.gd-st-running { color: var(--ink); font-weight: 700; }
.gd-st-done { color: var(--ink); }
.gd-status-dur { font-family: var(--mono); width: 4.4rem; flex: none; color: var(--muted); }
.gd-status-summary { color: #2a2a27; min-width: 0; overflow-wrap: anywhere; }
.gd-message { font-size: 0.82rem; color: var(--muted); padding: 0.1rem 0 0.3rem 0; }
</style>
"""


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def location(finding: Finding) -> str:
    return f"{finding.file}:{finding.line}" if finding.line else finding.file


def render_finding(finding: Finding) -> str:
    severity = finding.severity if finding.severity in SEVERITY_ORDER else "medium"
    rechecked = '<span class="gd-tag">rechecked</span>' if finding.rechecked else ""
    return (
        '<div class="gd-finding">'
        f'<div class="gd-finding-head"><span class="gd-badge sev-{severity}">{severity.upper()}</span>'
        f'<span class="gd-agent">{esc(finding.agent)}</span>'
        f'<span class="gd-loc">{esc(location(finding))}</span>'
        f'<span class="gd-conf">confidence {finding.confidence:.2f}</span>{rechecked}</div>'
        f'<div class="gd-finding-msg">{esc(finding.message)}</div>'
        "</div>"
    )


def render_changed_files(state: GitState) -> str:
    parts = [
        '<div class="gd-panel">',
        f'<div class="gd-panel-title">Changed files <span class="gd-count">{len(state.changed_files)}</span></div>',
    ]
    if not state.changed_files:
        parts.append('<div class="gd-muted">No changed files were parsed.</div>')
    listed = set()
    for change in state.changed_files:
        listed.add(change.path)
        if change.binary:
            continue
        findings = sorted(
            [f for f in state.findings if f.file == change.path],
            key=lambda f: (SEVERITY_ORDER.get(f.severity, 3), -f.confidence),
        )
        parts.append('<div class="gd-file">')
        parts.append(
            f'<div class="gd-file-head"><span class="gd-file-path">{esc(change.path)}</span>'
            f'<span class="gd-file-meta">{esc(change.status)} &middot; +{change.added_lines} &minus;{change.removed_lines}</span></div>'
        )
        if findings:
            parts.extend(render_finding(f) for f in findings)
        else:
            parts.append('<div class="gd-muted gd-none">No findings.</div>')
        parts.append("</div>")
    extras = sorted(
        [f for f in state.findings if f.file not in listed],
        key=lambda f: (SEVERITY_ORDER.get(f.severity, 3), -f.confidence),
    )
    if extras:
        parts.append('<div class="gd-file"><div class="gd-file-head"><span class="gd-file-path">Other findings</span></div>')
        parts.extend(render_finding(f) for f in extras)
        parts.append("</div>")
    skipped = [c for c in state.changed_files if c.binary]
    if skipped:
        reasons = sorted({c.skipped_reason or "binary" for c in skipped})
        word = "file" if len(skipped) == 1 else "files"
        parts.append(
            f'<div class="gd-skipped">{len(skipped)} {word} skipped: {esc(", ".join(reasons))} '
            f'({esc(", ".join(c.path for c in skipped))})</div>'
        )
    parts.append("</div>")
    return "".join(parts)


def render_right(state: GitState) -> str:
    parts = [
        '<div class="gd-panel">',
        '<div class="gd-panel-title">Risk</div>',
        f'<div class="gd-score">Risk score <span class="gd-score-num">{state.risk_score}</span>'
        f'<span class="gd-score-max">/ 100</span></div>',
    ]
    if state.risk_breakdown.details:
        parts.append(
            '<ul class="gd-breakdown">'
            + "".join(f"<li>{esc(detail)}</li>" for detail in state.risk_breakdown.details)
            + "</ul>"
        )
    parts.append("</div>")

    parts.append('<div class="gd-panel">')
    parts.append(f'<div class="gd-panel-title">Agent trace <span class="gd-count">{len(state.trace)}</span></div>')
    if state.trace:
        rows = "".join(
            f'<tr><td class="gd-mono">{esc(e.agent)}</td><td class="gd-mono">{esc(e.tool)}</td>'
            f'<td class="gd-mono gd-num">{e.duration:.3f}s</td><td>{esc(e.summary)}</td></tr>'
            for e in state.trace
        )
        parts.append(
            '<table class="gd-table"><thead><tr><th>Agent</th><th>Tool</th><th>Duration</th><th>Summary</th></tr></thead>'
            f"<tbody>{rows}</tbody></table>"
        )
    else:
        parts.append('<div class="gd-muted">No trace events.</div>')
    status = state.tests.status.replace("_", " ")
    parts.append(f'<div class="gd-tests">Tests: {esc(status)}. {esc(state.tests.summary)}</div>')
    parts.append("</div>")
    return "".join(parts)


def render_status(statuses: dict) -> str:
    rows = []
    for agent in AGENT_ORDER:
        entry = statuses.get(agent) or {"state": "pending", "duration": None, "summary": ""}
        state_name = entry.get("state", "pending")
        duration = entry.get("duration")
        dur_text = f"{duration:.3f}s" if isinstance(duration, (int, float)) else "&mdash;"
        rows.append(
            '<div class="gd-status-row">'
            f'<span class="gd-status-agent">{agent}</span>'
            f'<span class="gd-status-state gd-st-{esc(state_name)}">{esc(state_name)}</span>'
            f'<span class="gd-status-dur">{dur_text}</span>'
            f'<span class="gd-status-summary">{esc(entry.get("summary") or "")}</span>'
            "</div>"
        )
    return (
        '<div class="gd-panel"><div class="gd-panel-title">Run status</div>'
        + "".join(rows)
        + "</div>"
    )


def fresh_statuses() -> dict:
    return {agent: {"state": "pending", "duration": None, "summary": ""} for agent in AGENT_ORDER}


def record(statuses: dict, agent: str, event: TraceEvent) -> None:
    statuses[agent] = {"state": "done", "duration": event.duration, "summary": event.summary}


def apply_update(statuses: dict, node: str, payload: dict) -> None:
    if node == "repo":
        if payload.get("trace"):
            record(statuses, "repo", payload["trace"][-1])
        for agent in ("review", "security", "testing"):
            statuses[agent]["state"] = "running"
    elif node == "review":
        event = payload.get("review_event")
        if isinstance(event, TraceEvent):
            record(statuses, "review", event)
    elif node == "testing":
        event = payload.get("testing_event")
        if isinstance(event, TraceEvent):
            record(statuses, "testing", event)
    elif node == "security":
        event = payload.get("security_event")
        if isinstance(event, TraceEvent):
            record(statuses, "security", event)  # first pass, in parallel with review and testing
        elif payload.get("trace"):
            record(statuses, "security", payload["trace"][-1])  # feedback recheck
    elif node == "join":
        statuses["risk"]["state"] = "running"
        statuses["risk"]["summary"] = ""
    elif node == "risk":
        if payload.get("trace"):
            record(statuses, "risk", payload["trace"][-1])
        if payload.get("next_step") == "security":
            statuses["security"] = {"state": "running", "duration": None, "summary": "recheck"}
        else:
            statuses["report"]["state"] = "running"
    elif node == "report":
        if payload.get("trace"):
            record(statuses, "report", payload["trace"][-1])


def merge_update(current: GitState, payload: dict) -> GitState:
    allowed = {key: value for key, value in payload.items() if key in GitState.model_fields}
    return current.model_copy(update=allowed)


def execute_run(initial: GitState, status_slot) -> None:
    statuses = fresh_statuses()
    statuses["repo"]["state"] = "running"
    status_slot.markdown(render_status(statuses), unsafe_allow_html=True)
    current = initial
    try:
        for chunk in get_graph().stream(initial, stream_mode="updates"):
            for node, payload in (chunk or {}).items():
                if not isinstance(payload, dict):
                    continue
                apply_update(statuses, node, payload)
                current = merge_update(current, payload)
            status_slot.markdown(render_status(statuses), unsafe_allow_html=True)
        st.session_state["gd_state"] = current.model_dump()
        st.session_state["gd_statuses"] = statuses
        for agent in AGENT_ORDER:
            if statuses[agent]["state"] in {"pending", "running"}:
                statuses[agent]["state"] = "done"
        st.session_state["gd_error"] = ""
    except Exception as exc:  # the app must not crash on a failed run
        st.session_state["gd_error"] = f"{type(exc).__name__}: {exc}"
        st.session_state.pop("gd_state", None)
        st.session_state["gd_statuses"] = statuses
    status_slot.markdown(render_status(st.session_state.get("gd_statuses") or fresh_statuses()), unsafe_allow_html=True)


def main() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="gd-title">Gitdefender</div>'
        '<div class="gd-sub">Pull request risk analysis from the diff, a bandit scan, tests and an LLM review.</div>',
        unsafe_allow_html=True,
    )

    left, right = st.columns([3, 2], gap="medium")
    with left:
        url_value = st.text_input(
            "GitHub pull request URL",
            key="pr_url",
            placeholder="https://github.com/owner/repo/pull/123",
        )
    with right:
        uploaded = st.file_uploader("or upload a .diff file", type=["diff", "patch", "txt"], key="diff_file")

    run_col, demo_col, _ = st.columns([1, 1, 4], gap="small")
    run_clicked = run_col.button("Run analysis", type="primary", use_container_width=True)
    demo_clicked = demo_col.button("Load demo", use_container_width=True)

    status_slot = st.empty()
    message_slot = st.empty()

    if demo_clicked:
        execute_run(GitState(diff_path=str(DEMO_DIFF)), status_slot)
    elif run_clicked:
        url = (url_value or "").strip()
        if url:
            execute_run(GitState(pr_url=url), status_slot)
        elif uploaded is not None:
            raw = uploaded.getvalue()
            text = raw.decode("utf-8", errors="replace")
            execute_run(
                GitState(diff_text=text, target_root=str(ROOT), source=f"uploaded file: {uploaded.name}"),
                status_slot,
            )
        else:
            message_slot.markdown(
                '<div class="gd-message">Provide a PR URL or upload a .diff file, or use Load demo.</div>',
                unsafe_allow_html=True,
            )

    error = st.session_state.get("gd_error")
    state_data = st.session_state.get("gd_state")
    if state_data:
        state = GitState.model_validate(state_data)
        status_slot.markdown(
            render_status(st.session_state.get("gd_statuses") or fresh_statuses()), unsafe_allow_html=True
        )
        content = ""
        if state.errors:
            content += (
                '<div class="gd-panel"><div class="gd-panel-title">Errors</div>'
                + "".join(f'<div class="gd-message">{esc(error_text)}</div>' for error_text in state.errors)
                + "</div>"
            )
        left_col, right_col = st.columns([3, 2], gap="medium")
        content_left = render_changed_files(state)
        content_right = render_right(state)
        with left_col:
            st.markdown(content + content_left, unsafe_allow_html=True)
        with right_col:
            st.markdown(content_right, unsafe_allow_html=True)
    elif error:
        message_slot.markdown(
            f'<div class="gd-panel"><div class="gd-panel-title">Run failed</div>'
            f'<div class="gd-message">{esc(error)}</div></div>',
            unsafe_allow_html=True,
        )
    else:
        if not st.session_state.get("gd_statuses"):
            status_slot.markdown(
                '<div class="gd-panel"><div class="gd-panel-title">Run status</div>'
                '<div class="gd-message">No analysis loaded. Enter a PR URL or upload a .diff file, or use Load demo.</div>'
                "</div>",
                unsafe_allow_html=True,
            )


if __name__ == "__main__":
    main()
