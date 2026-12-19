"""LangGraph wiring: repo -> (review | security | testing in parallel) -> risk -> report,
with a feedback loop risk -> security for low-confidence findings."""
from langgraph.graph import END, START, StateGraph

import repo_agent, review_agent, security_agent, testing_agent, risk_agent, report_agent
from state import GitState, dedupe


def build():
    g = StateGraph(GitState)
    g.add_node("repo", repo_agent.run)
    g.add_node("review", review_agent.run)
    g.add_node("security", security_agent.run)
    g.add_node("testing", testing_agent.run)
    g.add_node("risk", risk_agent.run)
    g.add_node("report", report_agent.run)
    g.add_edge(START, "repo")
    for n in ("review", "security", "testing"):
        g.add_edge("repo", n)      # parallel fan-out
        g.add_edge(n, "risk")      # risk runs after any of them; on the re-check pass only security runs
    g.add_conditional_edges("risk", lambda s: "security" if s.needs_recheck else "report",
                            {"security": "security", "report": "report"})
    g.add_edge("report", END)
    return g.compile()


def _get(state, key):
    return state[key] if isinstance(state, dict) else getattr(state, key)


def to_result(state) -> dict:
    findings = [f.model_dump() if hasattr(f, "model_dump") else f for f in dedupe(_get(state, "findings"))]
    return {
        "source": _get(state, "source") or "uploaded diff",
        "files": _get(state, "files"),
        "diff_lines": _get(state, "diff_lines"),
        "stats": _get(state, "stats"),
        "findings": findings,
        "test_result": _get(state, "test_result"),
        "risk_score": _get(state, "risk_score"),
        "risk_label": _get(state, "risk_label"),
        "risk_breakdown": _get(state, "risk_breakdown"),
        "trace": _get(state, "trace"),
        "warnings": sorted(set(_get(state, "warnings"))),
        "report_markdown": _get(state, "report"),
    }


def stream(source: str = "", diff: str = "", demo: bool = False):
    """Yield ("agent", trace_event) as each agent finishes, then ("result", result_dict)."""
    graph = build()
    seen, last = 0, None
    for state in graph.stream(GitState(source=source, diff=diff, demo=demo), stream_mode="values"):
        last = state
        trace = _get(state, "trace")
        for event in trace[seen:]:
            yield "agent", event
        seen = len(trace)
    yield "result", to_result(last)
