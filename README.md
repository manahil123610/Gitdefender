# Gitdefender

Multi-agent risk analysis for pull request diffs. A local diff file or a GitHub PR URL goes in; a Markdown report with findings, test status, an agent trace and a 0 to 100 risk score comes out.

## Setup

Requirements: Python 3.11 or newer, network access for the LLM endpoint (optional: the pipeline degrades to bandit-only results without it).

```powershell
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and set:

- `LLM_BASE_URL`: OpenAI-compatible base URL
- `LLM_API_KEY`: API key
- `MODEL_NAME`: model name
- `GITHUB_TOKEN` (optional): GitHub token for private repositories or higher API rate limits

Configuration values are never printed or logged. `.env` is git-ignored.

## Architecture

Stack: Python 3.11+, LangGraph, Pydantic, Streamlit, bandit, pytest, OpenAI-compatible LLM.

Shared state is `GitState` in `state.py`. Every agent appends a trace event `(agent, tool, duration, summary)` to `state.trace`.

| File | Role |
|---|---|
| `repo_agent.py` | Fetches a PR diff and changed files from the GitHub API for a PR URL, or parses a local `.diff` file. Downloads PR head files into `.cache/` so local tools can scan them. |
| `review_agent.py` | Sends the diff to the LLM and turns its JSON answer into findings. |
| `security_agent.py` | Runs bandit on changed files that exist locally, then asks the LLM to label each hit real or false positive with confidence 0 to 1. Also performs the low-confidence recheck. |
| `testing_agent.py` | Runs pytest in the target folder with a 60 second timeout. |
| `risk_agent.py` | Computes the 0 to 100 score from finding severity, auth or payment files touched, tests changed and diff size, with a breakdown. Routes the feedback loop. |
| `report_agent.py` | Renders the Markdown report. |
| `graph.py` | LangGraph wiring and the `analyze()` helper. |
| `llm.py` | OpenAI-compatible client: env config, disk cache in `.cache/`, retries, JSON extraction. |
| `main.py` | CLI entry point. |
| `app.py` | Streamlit UI. |
| `eval.py` | Evaluation against `eval_data/`, writes `results.md`. |

Agent flow:

```
START -> repo -> review  --\
              -> security --> join -> risk --(low-confidence finding and recheck_count < 1)--> security
              -> testing --/              |
                                          +--(otherwise)--> report -> END
```

- `repo` runs first and records the diff, changed files and trace event.
- `review`, `security` and `testing` run in parallel. They write to separate state fields; the `join` node merges their findings and trace events into `state.findings` and `state.trace`.
- `risk` scores the result. If any finding has confidence below 0.6 and `recheck_count` is under 1, it increments `recheck_count` and sends control back to `security` for one recheck of the low-confidence findings. After the recheck the graph passes through `join` and `risk` again, then continues to `report`. The feedback step appears in the trace as `risk / feedback` followed by `security / llm-recheck`.
- `report` renders the Markdown report from the final state.

LLM behavior (`llm.py`):

- Every successful response is cached on disk in `.cache/` keyed by a hash of the model, system prompt and prompt. Delete `.cache/` to force fresh calls.
- Rate limit (HTTP 429) and timeout errors are retried up to 5 attempts in total, waiting 20, 40, 60 and 90 seconds between attempts.
- If the key is missing or invalid, or calls still fail, each agent degrades instead of crashing: review records no findings, security returns bandit-only findings at confidence 0.5, and the trace records the fallback. The feedback loop then triggers on the 0.5-confidence findings when possible.

## How to run

Demo (LLM-backed when `.env` is valid; uses the response cache when present):

```powershell
venv\Scripts\python.exe main.py demo_repo\sample_pr.diff
```

GitHub PR URL:

```powershell
venv\Scripts\python.exe main.py https://github.com/owner/repo/pull/123
```

Web UI (PR URL box, `.diff` upload, Run analysis, Load demo, per-agent status lines, changed files with findings on the left, risk score and breakdown plus agent trace on the right):

```powershell
venv\Scripts\python.exe -m streamlit run app.py
```

Evaluation (runs the graph and the single-call baseline on all diffs in `eval_data/`, prints a table and writes `results.md`):

```powershell
venv\Scripts\python.exe eval.py
```

To run a subset (for a quick check without waiting for ten diffs through the LLM):

```powershell
venv\Scripts\python.exe eval.py --cases case_01_sql_injection.diff,case_03_command_injection.diff,case_06_healthcheck.diff,case_08_docs.diff
```

## Demo data

`demo_repo/` is a small Flask app in its post-PR state:

- `db.py`: a SQL query built with `%` string formatting (SQL injection, bandit B608) and a hardcoded default admin password (bandit B105).
- `tokens.py`: a password reset token built with `random` (bandit B311). It is an ambiguous, low-confidence issue used to exercise the feedback loop.
- `app.py`: routes that use the two modules.
- `tests/test_db.py`: one passing pytest test.
- `sample_pr.diff`: the diff that introduces the SQL injection, the hardcoded password and the weak token generator.

## Evaluation

`eval_data/` holds 10 synthetic diffs (5 vulnerable, 5 clean) and `labels.csv`. `eval.py` runs the full graph and a baseline that is a single LLM call with no agents.

Decision rules:

- Graph: vulnerable when there is at least one high-severity finding with confidence 0.6 or more, or the risk score is 50 or more.
- Baseline: vulnerable when its JSON answer has `"vulnerable": true`.

The diffs are synthetic and were written and labeled by the same model that wrote them; see `results.md` for that statement alongside the numbers.

## Results

Recorded run in `results.md` (2026-12-19 12:48 UTC, LLM-backed): 4 of the 10 diffs in `eval_data/` were evaluated, 2 vulnerable (`case_01_sql_injection.diff`, `case_03_command_injection.diff`) and 2 clean (`case_06_healthcheck.diff`, `case_08_docs.diff`). They were selected with `eval.py --cases` to keep the run time down because LLM calls were slow under rate limiting. Run `venv\Scripts\python.exe eval.py` without `--cases` to evaluate all 10 diffs.

| System | Precision | Recall | False-positive rate | Accuracy | TP | FP | TN | FN |
|---|---|---|---|---|---|---|---|---|
| Graph (multi-agent) | 1.00 | 1.00 | 0.00 | 1.00 | 2 | 0 | 2 | 0 |
| Baseline (single LLM call) | 1.00 | 1.00 | 0.00 | 1.00 | 2 | 0 | 2 | 0 |

Both systems classified all four selected diffs correctly: the graph gave risk scores 83 and 63 for the two vulnerable diffs and 18 for each clean diff. With four diffs these numbers are a smoke test of the pipeline and baseline, not a meaningful head-to-head comparison. In an earlier stopped run on the full set, the graph also flagged `case_03_command_injection.diff` and `case_01_sql_injection.diff`, but missed `case_02_hardcoded_secret.diff` (risk score 38, no finding with high severity) while the baseline flagged it; that is a real example of a graph false negative and is recorded in `NOTES.md`.

## Notes and limits

- Assumptions and design choices are listed in `NOTES.md`.
- Bandit and pytest only see files that exist locally. A remote PR URL downloads the changed files only; tests from a PR are not run in a full checkout with its dependencies.
- Risk scores and LLM confidence values are heuristics, not proof of a vulnerability.
