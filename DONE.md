# Gitdefender: done checklist

All checks below were run on Windows with PowerShell, from the project folder, using `venv\Scripts\python.exe` (Python 3.12.10). `.env` was never read or printed; only `llm.is_configured()` (true) and LLM call results were observed. The LLM key was valid, so the recorded results are LLM-backed, not fallback mode.

## [x] pip install from requirements.txt works in the venv

- Command: `cmd /c "venv\Scripts\python.exe -m pip install -r requirements.txt"` -> exit code 0, requirements already satisfied.
- `venv\Scripts\python.exe -m pip check` -> `No broken requirements found.`
- Installed key packages: langgraph 1.3.5, streamlit 1.68.0, bandit 1.9.4, openai 3.74.1, pydantic 2.14.4, pytest 9.2.0, python-dotenv 1.2.4, requests 2.34.2.
- Note: the very first install failed with "No space left on device" (about 250 MB free, pip cache about 1 GB). `venv\Scripts\python.exe -m pip cache purge` freed the cache and the install then succeeded. No project files were removed.

## [x] main.py sample_pr.diff prints a report with both planted bugs

- Command: `venv\Scripts\python.exe main.py demo_repo\sample_pr.diff` -> exit code 0, empty stderr.
- Risk score 86 / 100, 3 changed files (`app.py`, `db.py`, `tokens.py`, 31 added, 3 removed).
- SQL injection flagged by both agents:
  - `| high | review | db.py:16 | 1.00 | SQL injection via string formatting in find_user query |`
  - `| medium | security | db.py:22 | 0.95 | B608 hardcoded_sql_expressions: Possible SQL injection vector through string-based query construction. ... |`
- Hardcoded password flagged by both agents:
  - `| high | review | db.py:4 | 1.00 | Hardcoded admin password in database module |`
  - `| low | security | db.py:4 | 0.85 | B105 hardcoded_password_string: Possible hardcoded password: 'Summer2024!'. ... |`
- pytest: `Status: passed. 1 passed in 0.05s`.

## [x] the feedback loop triggered at least once (shown in the trace)

Trace lines from the report printed by `main.py demo_repo\sample_pr.diff`:

```
| repo | diff-file | 0.002 | 3 file(s) changed, 31 added, 3 removed |
| review | llm | 0.004 | 5 finding(s) from diff review |
| security | bandit+llm | 1.885 | 4 bandit hit(s): 3 real, 1 false positive(s) |
| testing | pytest | 5.007 | 1 passed in 0.05s |
| risk | scoring | 0.000 | Risk score 86/100 |
| risk | feedback | 0.000 | 1 finding(s) below 0.6 confidence: security at tokens.py:10 (0.50); sending back to security (recheck 1 of 1) |
| security | llm-recheck | 0.019 | rechecked 1 low-confidence finding(s): 1 kept, 0 dropped |
| risk | scoring | 0.000 | Risk score 86/100 |
| report | markdown | 0.000 | Report generated: 8 finding(s), risk score 86/100 |
```

(Durations shown are from the final rerun, where LLM responses came from the disk cache. The first live run recorded 317.094s for review, 37.582s for security, 7.714s for pytest, 0.001s for risk scoring, 0.001s for feedback, 21.669s for llm-recheck, 0.002s for the second risk scoring and 0.001s for report, with the same summaries and the same feedback event.)

The low-confidence finding comes naturally from `tokens.py`: the PR adds a password reset token built with `random` (bandit B311), which the security agent labels real at confidence 0.50 (capped at 0.55 for ambiguous rules on the first pass). Risk routes it back to security; the recheck raises it to 0.90 and marks it rechecked. Fallback behavior was also verified separately by overriding `LLM_API_KEY` with a placeholder: review and security fell back (bandit-only findings at confidence 0.5, 4 findings, score 65), the feedback loop still triggered, the recheck fallback kept the findings, and the graph finished without crashing.

## [x] streamlit run app.py starts with no errors

- Command (background): `venv\Scripts\python.exe -m streamlit run app.py --server.headless true --server.port 8766 --browser.gatherUsageStats false`.
- `GET http://localhost:8766/_stcore/health` -> `200 ok`; `GET http://localhost:8766/` -> `200`; stderr only `Uvicorn server started on :::8766`; process stopped afterwards.
- Streamlit `AppTest` on `app.py`: initial render has no exception; clicking `Load demo` runs the graph with 0 exceptions and renders both planted bugs, the rechecked confidence 0.90, the agent trace table, risk score 86, and the changed files panel.

## [x] eval.py ran and results.md exists with precision, recall and the baseline comparison

- Scope note: the first full 10-diff run was stopped because LLM calls were slow under rate-limit/timeout retries (3 cases finished in about 11 minutes). As instructed, `eval.py` was then run on 4 diffs (2 vulnerable, 2 clean) with `--cases`, and that run wrote `results.md`.
- Command: `venv\Scripts\python.exe eval.py --cases case_01_sql_injection.diff,case_03_command_injection.diff,case_06_healthcheck.diff,case_08_docs.diff` -> exit code 0, 79.2s, `results.md` written.
- Results (`results.md`, 2026-12-19 12:48 UTC, Mode: LLM-backed):

| System | Precision | Recall | False-positive rate | Accuracy | TP | FP | TN | FN |
|---|---|---|---|---|---|---|---|---|
| Graph (multi-agent) | 1.00 | 1.00 | 0.00 | 1.00 | 2 | 0 | 2 | 0 |
| Baseline (single LLM call) | 1.00 | 1.00 | 0.00 | 1.00 | 2 | 0 | 2 | 0 |

- `results.md` states that the diffs are synthetic and labeled by the same model that wrote them, and that only 4 of 10 diffs were executed (the other 6 remain in `eval_data/` and `labels.csv`; `eval.py` without `--cases` runs all 10). `eval_data/` contains all 10 diffs (5 vulnerable, 5 clean) and `labels.csv`.
- For transparency: in the stopped full run, the graph also flagged case_01 (score 83) and case_03 (score 63) and missed case_02 hardcoded secret (score 38, no high-severity finding) while the baseline flagged it. With 4 cases the metrics above are a smoke test, not a meaningful comparison. This is recorded in `NOTES.md` and `README.md`.

## [x] README.md, NOTES.md, DONE.md exist

- `README.md`: setup, architecture with the agent flow and feedback loop, how to run (CLI, UI, eval), demo data, evaluation method, results table, limits.
- `NOTES.md`: every assumption and design choice (retry budget, cache, fallback, bandit rules and ambiguous-test cap, scoring weights, graph join, UI behavior, eval rules and partial-run history, environment).
- `DONE.md`: this file.

## [x] everything is committed

- Commits: Step 0 (instructions and ignore rules), Step 1 (base dependencies, state, LLM wrapper), Step 2 (six agents), Step 3 (demo repo and sample diff), Step 4 (graph and CLI), Step 5 (Streamlit UI), Step 6 (eval set, eval script, results), Step 7 (docs and final fixes).
- `.env` is git-ignored and was never read or printed. `.cache/` and `venv/` are git-ignored. `git status` is clean after the final commit.
