"""Risk agent: transparent 0-100 score from four factors, and the decision to send findings back for a re-check."""
import re

from agent_base import traced
from state import dedupe

WEIGHT = {"high": 25, "medium": 12, "low": 4}
SENSITIVE = re.compile(r"(auth|login|password|passwd|payment|billing|secret|crypto|session|token|permission)", re.I)
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*|_test\.[a-z]+$")


@traced("Risk agent", "scoring")
def run(state):
    findings = dedupe(state.findings)
    sev = min(50, round(sum(WEIGHT.get(f.severity, 0) * f.confidence for f in findings)))
    sensitive_files = [f for f in state.files if SENSITIVE.search(f)]
    sensitive_code = any(SENSITIVE.search(l["x"]) for ls in state.diff_lines.values() for l in ls if l["t"] == "+")
    sens = 20 if sensitive_files else (10 if sensitive_code else 0)
    tests_changed = any(TEST_PATH.search(f) for f in state.files)
    tests = (0 if tests_changed else 10) + (5 if state.test_result.get("status") == "failed" else 0)
    churn = state.stats.get("added", 0) + state.stats.get("removed", 0)
    size = 15 if churn > 400 else 8 if churn > 150 else 3 if churn > 50 else 0
    breakdown = [
        {"factor": "Finding severity (weighted by confidence)", "points": sev, "max": 50,
         "note": f"{len(findings)} findings"},
        {"factor": "Touches sensitive code", "points": sens, "max": 20,
         "note": ", ".join(sensitive_files[:3]) or ("sensitive terms in added lines" if sensitive_code else "none")},
        {"factor": "Test coverage of the change", "points": tests, "max": 15,
         "note": "no test files changed" if not tests_changed else "tests changed"},
        {"factor": "Size of the change", "points": size, "max": 15, "note": f"{churn} lines changed"},
    ]
    score = min(100, sum(b["points"] for b in breakdown))
    label = "Low risk" if score < 30 else "Medium risk" if score < 60 else "High risk"
    low = [f for f in findings if f.confidence < 0.6 and not f.rechecked]
    needs = bool(low) and state.recheck_count < 1
    update = {"risk_score": score, "risk_label": label, "risk_breakdown": breakdown,
              "needs_recheck": needs, "recheck_count": state.recheck_count + (1 if needs else 0)}
    return update, f"score {score}/100 ({label.lower()})" + ("; sending low-confidence findings back to Security" if needs else "")
