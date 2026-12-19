"""LangGraph wiring for Gitdefender.

Flow: repo -> (review, security, testing in parallel) -> join -> risk.
Feedback loop: risk -> security when a finding has confidence below 0.6 and recheck_count < 1.
Then risk -> report.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from repo_agent import repo_node
from report_agent import report_node
from review_agent import review_node
from risk_agent import risk_node
from security_agent import security_node
from state import GitState
from testing_agent import testing_node

_GRAPH = None

NODE_ORDER = ("repo", "review", "security", "testing", "join", "risk", "report")


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def join_node(state: GitState | dict) -> dict:
    """Fan-in: merge the parallel branches' findings and trace events into the shared lists."""
    state = _as_state(state)
    events = [e for e in (state.review_event, state.security_event, state.testing_event) if e is not None]
    new_findings = list(state.review_findings) + list(state.security_findings)
    return {
        "trace": state.trace + events,
        "findings": state.findings + new_findings,
        "review_findings": [],
        "security_findings": [],
        "review_event": None,
        "security_event": None,
        "testing_event": None,
    }


def route_after_risk(state: GitState | dict) -> str:
    state = _as_state(state)
    return "security" if state.next_step == "security" else "report"


def build_graph():
    builder = StateGraph(GitState)
    builder.add_node("repo", repo_node)
    builder.add_node("review", review_node)
    builder.add_node("security", security_node)
    builder.add_node("testing", testing_node)
    builder.add_node("join", join_node)
    builder.add_node("risk", risk_node)
    builder.add_node("report", report_node)

    builder.add_edge(START, "repo")
    builder.add_edge("repo", "review")
    builder.add_edge("repo", "security")
    builder.add_edge("repo", "testing")
    builder.add_edge("review", "join")
    builder.add_edge("security", "join")
    builder.add_edge("testing", "join")
    builder.add_edge("join", "risk")
    builder.add_conditional_edges("risk", route_after_risk, {"security": "security", "report": "report"})
    builder.add_edge("report", END)
    return builder.compile()


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


def analyze(
    pr_url: str | None = None,
    diff_path: str | None = None,
    diff_text: str | None = None,
    target_root: str | None = None,
    source: str = "",
) -> GitState:
    """Run the full graph and return the final GitState."""
    initial = GitState(
        pr_url=pr_url or "",
        diff_path=diff_path or "",
        diff_text=diff_text or "",
        target_root=target_root or "",
        source=source,
    )
    result = get_graph().invoke(initial)
    return GitState.model_validate(result)
