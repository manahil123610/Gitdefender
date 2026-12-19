"""Review agent: LLM reads the diff and reports problems; simple rules if the LLM is unavailable."""
import re

import llm
from agent_base import traced
from state import Finding

RULES = [
    (re.compile(r"\bdebug\s*=\s*True\b"), "Debug mode enabled", "medium"),
    (re.compile(r"^\s*except\s*:\s*$"), "Bare except hides errors", "low"),
    (re.compile(r"\b(eval|exec)\s*\("), "Use of eval/exec on dynamic input", "high"),
    (re.compile(r"verify\s*=\s*False"), "TLS certificate verification disabled", "high"),
    (re.compile(r"\b(TODO|FIXME|HACK)\b"), "Unfinished code marker", "low"),
]

PROMPT = """You are reviewing a pull request diff. Report real problems INTRODUCED by the added lines:
bugs, security issues, unsafe patterns, missing error handling. Ignore style.
Return ONLY a JSON array of objects: {{"file": str, "line": int, "issue": str, "severity": "high"|"medium"|"low", "confidence": number between 0 and 1}}.
"line" is the line number in the new file. Return [] if there is nothing.

DIFF:
{diff}"""


def _rules(state):
    out = []
    for f, lines in state.diff_lines.items():
        for l in lines:
            if l["t"] != "+":
                continue
            for rx, issue, sev in RULES:
                if rx.search(l["x"]):
                    out.append(Finding(agent="Review agent", file=f, line=l["n"], issue=issue,
                                       severity=sev, confidence=0.5))
    return out


@traced("Review agent", "llm")
def run(state):
    try:
        data = llm.extract_json(llm.ask(PROMPT.format(diff=state.diff[:12000])))
        findings = []
        for d in data if isinstance(data, list) else []:
            if d.get("file") not in state.files:
                continue
            sev = str(d.get("severity", "low")).lower()
            findings.append(Finding(
                agent="Review agent", file=d["file"], line=int(d.get("line") or 0),
                issue=str(d.get("issue", ""))[:300], severity=sev if sev in ("high", "medium", "low") else "low",
                confidence=max(0.0, min(1.0, float(d.get("confidence", 0.6))))))
        return {"findings": findings}, f"{len(findings)} findings from the model"
    except (llm.LLMUnavailable, ValueError, TypeError) as e:
        findings = _rules(state)
        return ({"findings": findings, "warnings": [f"Language model unavailable ({str(e)[:80]}): review used static rules only."]},
                f"{len(findings)} findings from static rules (model unavailable)", "degraded")
