"""Security agent: bandit on the changed Python lines, regex secret scan, LLM triage.
On a re-check pass it re-examines low-confidence findings using the other agents' findings."""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import llm
from agent_base import traced
from state import Finding, dedupe

SECRET_RX = re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[\"'][^\"']{4,}[\"']")
CONF = {"HIGH": 0.9, "MEDIUM": 0.7, "LOW": 0.5}


def _rebuild(lines):
    """Rebuild the new version of a file so bandit line numbers match the diff."""
    size = max((l["n"] or 0) for l in lines)
    arr = [""] * size
    for l in lines:
        if l["t"] in "+ " and l["n"]:
            arr[l["n"] - 1] = l["x"]
    return "\n".join(arr) + "\n"


def _bandit(state):
    out, scanned = [], set()
    with tempfile.TemporaryDirectory() as tmp:
        for f, lines in state.diff_lines.items():
            if f.endswith(".py") and any(l["t"] == "+" for l in lines):
                p = Path(tmp) / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(_rebuild(lines), encoding="utf-8")
        if not any(Path(tmp).rglob("*.py")):
            return out, scanned
        proc = subprocess.run([sys.executable, "-m", "bandit", "-r", tmp, "-f", "json", "-q"],
                              capture_output=True, text=True, timeout=60)
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            return out, scanned
        failed = {Path(e["filename"]).relative_to(tmp).as_posix() for e in data.get("errors", []) if "filename" in e}
        for rel in {p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*.py")} - failed:
            scanned.add(rel)
        for r in data.get("results", []):
            rel = Path(r["filename"]).relative_to(tmp).as_posix()
            added = {l["n"] for l in state.diff_lines.get(rel, []) if l["t"] == "+"}
            if r["line_number"] not in added:
                continue
            out.append(Finding(agent="Security agent", file=rel, line=r["line_number"],
                               issue=f"{r['issue_text']} ({r['test_id']})",
                               severity=r["issue_severity"].lower(),
                               confidence=CONF.get(r["issue_confidence"], 0.5)))
    return out, scanned


def _secrets(state, known):
    out = []
    for f, lines in state.diff_lines.items():
        for l in lines:
            if l["t"] == "+" and SECRET_RX.search(l["x"]) and (f, l["n"]) not in known:
                out.append(Finding(agent="Security agent", file=f, line=l["n"],
                                   issue="Possible hardcoded secret", severity="medium", confidence=0.6))
    return out


def _context(state, f, line, radius=6):
    rows = [l for l in state.diff_lines.get(f, []) if l["t"] != "-" and l["n"] and abs(l["n"] - line) <= radius]
    return "\n".join(f"{l['n']}: {l['x']}" for l in rows)


def _triage(state, findings):
    items = [{"id": i, "file": f.file, "line": f.line, "issue": f.issue, "code": _context(state, f.file, f.line)}
             for i, f in enumerate(findings)]
    prompt = ("For each static-analysis result decide if it is a real vulnerability in this code. "
              'Return ONLY a JSON array of {"id": int, "real": bool, "confidence": number 0..1}.\n\n'
              + json.dumps(items)[:9000])
    verdicts = {d["id"]: d for d in llm.extract_json(llm.ask(prompt)) if isinstance(d, dict) and "id" in d}
    kept, dropped = [], 0
    for i, f in enumerate(findings):
        v = verdicts.get(i)
        if v and v.get("real") is False:
            dropped += 1
            continue
        if v and isinstance(v.get("confidence"), (int, float)):
            f.confidence = max(0.0, min(1.0, float(v["confidence"])))
        kept.append(f)
    return kept, dropped


def _recheck(state):
    low = [f for f in dedupe(state.findings) if f.agent == "Security agent" and f.confidence < 0.6 and not f.rechecked]
    others = [f for f in dedupe(state.findings) if f.agent != "Security agent"]
    updated = []
    for f in low:
        corroborated = any(o.file == f.file and abs(o.line - f.line) <= 2 for o in others)
        conf = f.confidence
        if corroborated:
            conf = max(conf, 0.8)           # the Review agent independently flagged the same place
        elif llm.available():
            try:
                ans = llm.extract_json(llm.ask(
                    "Is this a real security vulnerability? Return ONLY JSON {\"real\": bool, \"confidence\": number 0..1}.\n"
                    f"Issue: {f.issue}\nCode:\n{_context(state, f.file, f.line, 10)}"))
                conf = float(ans.get("confidence", conf)) if ans.get("real") else min(conf, 0.3)
            except (llm.LLMUnavailable, ValueError, TypeError, AttributeError):
                pass
        updated.append(f.model_copy(update={"confidence": max(0.0, min(1.0, conf)), "rechecked": True}))
    return updated


@traced("Security agent", "bandit + llm")
def run(state):
    if state.needs_recheck:
        updated = _recheck(state)
        raised = sum(1 for f in updated if f.confidence >= 0.6)
        return ({"findings": updated},
                f"re-checked {len(updated)} low-confidence findings; {raised} now above 0.6",
                "ok", "re-check")
    found, scanned = _bandit(state)
    known = {(f.file, f.line) for f in found}
    found += _secrets(state, known)
    warnings, note = [], ""
    if found:
        try:
            found, dropped = _triage(state, found)
            note = f", {dropped} false positives removed"
        except (llm.LLMUnavailable, ValueError, TypeError) as e:
            warnings.append(f"Language model unavailable ({str(e)[:80]}): security findings are static analysis only.")
            note = ", model unavailable"
    return ({"findings": found, "warnings": warnings},
            f"{len(found)} findings in {len(scanned)} Python files{note}", "degraded" if warnings else "ok")
