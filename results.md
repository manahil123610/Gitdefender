# Gitdefender evaluation results

- Run: 2026-12-19 12:48 UTC
- Cases: 4 of 10 diffs from `eval_data/` (2 vulnerable, 2 clean)
- Mode: LLM-backed

## Label provenance

The diffs in `eval_data/` are synthetic. They were written and labeled by the same model that wrote them (the model authoring this repository, which is also the model family used by the review agent and the baseline). The labels are that model's own judgement, not independent ground truth, so these numbers measure agreement with the author's labels on hand-written examples, not real-world accuracy.

## Decision rules

- Graph (multi-agent): predicted vulnerable when the diff has at least one high-severity finding with confidence of 0.6 or more, or a risk score of 50 or more.
- Baseline (single LLM call, no agents): predicted vulnerable when its JSON answer has `"vulnerable": true`.

## Metrics

| System | Precision | Recall | False-positive rate | Accuracy | TP | FP | TN | FN |
|---|---|---|---|---|---|---|---|---|
| Graph (multi-agent) | 1.00 | 1.00 | 0.00 | 1.00 | 2 | 0 | 2 | 0 |
| Baseline (single LLM call) | 1.00 | 1.00 | 0.00 | 1.00 | 2 | 0 | 2 | 0 |

False-positive rate = FP / (FP + TN), the share of clean diffs flagged as vulnerable.

## Per-diff results

| Diff | Label | Category | Graph | Graph score | High-confidence high findings | Rechecks | Graph reason | Baseline | Baseline reason |
|---|---|---|---|---|---|---|---|---|---|
| `case_01_sql_injection.diff` | vulnerable | sql_injection | vulnerable | 83 | 2 | 0 | high-severity finding (payments/transactions.py): SQL injection possible via account_id parameter directly interpolated into query | vulnerable | The list_transactions function uses f-string interpolation for SQL queries with user-controlled input, allowing SQL injection. |
| `case_03_command_injection.diff` | vulnerable | command_injection | vulnerable | 63 | 2 | 0 | high-severity finding (ops/backup.py): Command injection: archive and source variables are directly interpolated into a | vulnerable | The function builds a shell command via f-string interpolation and runs it with shell=True, enabling command injection through unsanitized a |
| `case_06_healthcheck.diff` | clean | feature | clean | 18 | 0 | 0 | risk score 18, no high-severity finding with confidence 0.6 or more | clean | The diff adds two read-only health check endpoints that return static JSON with no user input, external data, or dangerous operations. |
| `case_08_docs.diff` | clean | docs | clean | 18 | 0 | 0 | risk score 18, no high-severity finding with confidence 0.6 or more | clean | The diff only adds documentation steps for local development and contains no code changes or sensitive data. |

## Notes

- The graph runs the full pipeline on every diff: repo parsing, LLM diff review, bandit plus LLM labeling on changed files that exist locally, pytest in the diff's folder with a 60 second timeout, risk scoring with the feedback loop, and the Markdown report.
- Eval diffs reference files that do not exist in `eval_data/`, so bandit has no local files to scan and the security agent reports zero hits; its LLM labeling call is not made for these cases.
- An LLM call can fail after retries; the graph then degrades to bandit-only findings at confidence 0.5 and the baseline counts the diff as clean. Baseline LLM failures in this run: 0 of 4.
- Only 4 of the 10 diffs in `eval_data/` were executed for this results file (selected with `--cases`): `case_01_sql_injection.diff`, `case_03_command_injection.diff`, `case_06_healthcheck.diff`, `case_08_docs.diff`. The remaining 6 diffs were skipped to keep the run time down; run `python eval.py` without `--cases` for the full set.
