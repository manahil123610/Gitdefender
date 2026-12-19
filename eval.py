"""Evaluation: run the graph and a single-call LLM baseline on eval_data, write results.md."""
from __future__ import annotations

import argparse
import csv
import time
from datetime import datetime, timezone
from pathlib import Path

import llm
from graph import analyze
from state import GitState

ROOT = Path(__file__).resolve().parent
EVAL_DIR = ROOT / "eval_data"
LABELS_PATH = EVAL_DIR / "labels.csv"
RESULTS_PATH = ROOT / "results.md"
POSITIVE_SCORE = 50

BASELINE_SYSTEM = (
    "You are a code security reviewer. Decide whether the pull request diff introduces a security "
    "vulnerability (injection, hardcoded secret, auth bypass, path traversal, unsafe deserialization, "
    "or similar). Return JSON only, no prose: "
    '{"vulnerable": true or false, "reason": "one plain sentence"}.'
)


def graph_decision(state: GitState) -> tuple[bool, str]:
    high = [f for f in state.findings if f.severity == "high" and f.confidence >= 0.6]
    if high:
        top = max(high, key=lambda f: f.confidence)
        return True, f"high-severity finding ({top.file}): {top.message[:80]}"
    if state.risk_score >= POSITIVE_SCORE:
        return True, f"risk score {state.risk_score} is {POSITIVE_SCORE} or more"
    return False, f"risk score {state.risk_score}, no high-severity finding with confidence 0.6 or more"


def baseline_decision(diff_text: str) -> tuple[bool, str, bool]:
    """Single LLM call with no agents. Returns (vulnerable, reason, llm_failed)."""
    prompt = "Review this pull request diff.\n\n" + diff_text[:12000]
    try:
        payload = llm.chat_json(prompt, system=BASELINE_SYSTEM)
    except Exception as exc:
        return False, f"LLM unavailable: {str(exc)[:100]}", True
    if not isinstance(payload, dict):
        return False, "invalid baseline JSON", True
    value = payload.get("vulnerable")
    if isinstance(value, str):
        value = value.strip().lower() in {"true", "yes", "1"}
    return bool(value), str(payload.get("reason") or "")[:140], False


def compute_metrics(rows: list[dict], key: str) -> dict:
    tp = sum(1 for r in rows if r["label"] == "vulnerable" and r[key])
    fn = sum(1 for r in rows if r["label"] == "vulnerable" and not r[key])
    fp = sum(1 for r in rows if r["label"] == "clean" and r[key])
    tn = sum(1 for r in rows if r["label"] == "clean" and not r[key])
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    accuracy = (tp + tn) / len(rows) if rows else 0.0
    return {
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": precision, "recall": recall, "fpr": fpr, "accuracy": accuracy,
    }


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def render_results(
    rows: list[dict], graph_m: dict, base_m: dict, fallback_mode: bool, total_cases: int
) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    mode = "fallback mode (LLM unavailable or invalid); LLM-backed results need a rerun" if fallback_mode else "LLM-backed"
    case_line = (
        f"- Cases: {len(rows)} of {total_cases} diffs from `eval_data/` "
        f"({sum(1 for r in rows if r['label'] == 'vulnerable')} vulnerable, "
        f"{sum(1 for r in rows if r['label'] == 'clean')} clean)"
    )
    lines = [
        "# Gitdefender evaluation results",
        "",
        f"- Run: {now}",
        case_line,
        f"- Mode: {mode}",
        "",
        "## Label provenance",
        "",
        "The diffs in `eval_data/` are synthetic. They were written and labeled by the same model that wrote "
        "them (the model authoring this repository, which is also the model family used by the review agent and "
        "the baseline). The labels are that model's own judgement, not independent ground truth, so these "
        "numbers measure agreement with the author's labels on hand-written examples, not real-world accuracy.",
        "",
        "## Decision rules",
        "",
        f"- Graph (multi-agent): predicted vulnerable when the diff has at least one high-severity finding with "
        f"confidence of 0.6 or more, or a risk score of {POSITIVE_SCORE} or more.",
        "- Baseline (single LLM call, no agents): predicted vulnerable when its JSON answer has `\"vulnerable\": true`.",
        "",
        "## Metrics",
        "",
        "| System | Precision | Recall | False-positive rate | Accuracy | TP | FP | TN | FN |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, m in (("Graph (multi-agent)", graph_m), ("Baseline (single LLM call)", base_m)):
        lines.append(
            f"| {name} | {m['precision']:.2f} | {m['recall']:.2f} | {m['fpr']:.2f} | "
            f"{m['accuracy']:.2f} | {m['tp']} | {m['fp']} | {m['tn']} | {m['fn']} |"
        )
    lines += [
        "",
        "False-positive rate = FP / (FP + TN), the share of clean diffs flagged as vulnerable.",
        "",
        "## Per-diff results",
        "",
        "| Diff | Label | Category | Graph | Graph score | High-confidence high findings | Rechecks | Graph reason | Baseline | Baseline reason |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| `{r['diff']}` | {r['label']} | {_cell(r['category'])} | "
            f"{'vulnerable' if r['graph_pred'] else 'clean'} | {r['risk_score']} | {r['high_findings']} | "
            f"{r['rechecks']} | {_cell(r['graph_reason'])} | {'vulnerable' if r['base_pred'] else 'clean'} | {_cell(r['base_reason'])} |"
        )
    partial_note = ""
    if len(rows) < total_cases:
        names = ", ".join(f"`{r['diff']}`" for r in rows)
        partial_note = (
            f"- Only {len(rows)} of the {total_cases} diffs in `eval_data/` were executed for this results file "
            f"(selected with `--cases`): {names}. The remaining {total_cases - len(rows)} diffs were skipped to keep "
            "the run time down; run `python eval.py` without `--cases` for the full set."
        )
    lines += [
        "",
        "## Notes",
        "",
        "- The graph runs the full pipeline on every diff: repo parsing, LLM diff review, bandit plus LLM labeling "
        "on changed files that exist locally, pytest in the diff's folder with a 60 second timeout, risk scoring "
        "with the feedback loop, and the Markdown report.",
        "- Eval diffs reference files that do not exist in `eval_data/`, so bandit has no local files to scan and "
        "the security agent reports zero hits; its LLM labeling call is not made for these cases.",
        f"- An LLM call can fail after retries; the graph then degrades to bandit-only findings at confidence 0.5 "
        f"and the baseline counts the diff as clean. Baseline LLM failures in this run: "
        f"{sum(1 for r in rows if r['base_failed'])} of {len(rows)}.",
    ]
    if partial_note:
        lines.append(partial_note)
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Gitdefender evaluation on eval_data/.")
    parser.add_argument("--limit", type=int, default=0, help="only run the first N cases (debugging)")
    parser.add_argument("--cases", default="", help="comma-separated diff file names from eval_data/ to run")
    args = parser.parse_args(argv)

    with LABELS_PATH.open(newline="", encoding="utf-8") as handle:
        all_cases = list(csv.DictReader(handle))
    total_cases = len(all_cases)
    cases = all_cases
    if args.cases.strip():
        wanted = [name.strip() for name in args.cases.split(",") if name.strip()]
        known = {case["diff_file"] for case in all_cases}
        unknown = [name for name in wanted if name not in known]
        if unknown:
            parser.error(f"unknown diff file(s) for --cases: {', '.join(unknown)}")
        cases = [case for case in all_cases if case["diff_file"] in wanted]
    if args.limit and args.limit > 0:
        cases = cases[: args.limit]

    rows: list[dict] = []
    started = time.perf_counter()
    for index, case in enumerate(cases, start=1):
        diff_path = EVAL_DIR / case["diff_file"]
        diff_text = diff_path.read_text(encoding="utf-8", errors="replace")
        t0 = time.perf_counter()
        try:
            state = analyze(diff_path=str(diff_path))
        except Exception as exc:  # keep the evaluation running even if one case fails
            state = GitState(errors=[f"{type(exc).__name__}: {exc}"])
        graph_seconds = time.perf_counter() - t0
        graph_pred, graph_reason = graph_decision(state)
        base_pred, base_reason, base_failed = baseline_decision(diff_text)
        high_count = sum(1 for f in state.findings if f.severity == "high" and f.confidence >= 0.6)
        row = {
            "diff": case["diff_file"],
            "label": case["label"].strip().lower(),
            "category": case["category"],
            "graph_pred": graph_pred,
            "graph_reason": graph_reason,
            "risk_score": state.risk_score,
            "high_findings": high_count,
            "rechecks": state.recheck_count,
            "findings": len(state.findings),
            "graph_seconds": round(graph_seconds, 1),
            "base_pred": base_pred,
            "base_reason": base_reason,
            "base_failed": base_failed,
        }
        rows.append(row)
        print(
            f"[{index}/{len(cases)}] {row['diff']}: label={row['label']} "
            f"graph={'vulnerable' if graph_pred else 'clean'} (score {row['risk_score']}, {high_count} high) "
            f"baseline={'vulnerable' if base_pred else 'clean'} ({graph_seconds:.1f}s)",
            flush=True,
        )

    graph_m = compute_metrics(rows, "graph_pred")
    base_m = compute_metrics(rows, "base_pred")
    fallback_mode = (not llm.is_configured()) or all(r["base_failed"] for r in rows)
    results = render_results(rows, graph_m, base_m, fallback_mode, total_cases)
    RESULTS_PATH.write_text(results, encoding="utf-8")

    print("")
    print("system                      precision  recall  fpr   accuracy  tp fp tn fn")
    for name, m in (("graph (multi-agent)", graph_m), ("baseline (single call)", base_m)):
        print(
            f"{name:<27} {m['precision']:.2f}       {m['recall']:.2f}    {m['fpr']:.2f}  "
            f"{m['accuracy']:.2f}      {m['tp']}  {m['fp']}  {m['tn']}  {m['fn']}"
        )
    print(f"wrote {RESULTS_PATH.name} in {time.perf_counter() - started:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
