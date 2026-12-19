---
title: Gitdefender
sdk: docker
app_port: 7860
pinned: false
---

# Gitdefender

Multi-agent risk analysis for pull request diffs. A local diff file, a `.diff` upload or a GitHub PR URL goes in; a Markdown report with findings, test status, an agent trace and a 0 to 100 risk score comes out. Interfaces: CLI (`main.py`), Streamlit app (`app.py`), and a FastAPI backend with a static web review workbench (`api.py`, `index.py`, `public/`).

## Setup

Requirements: Python 3.11 or newer, network access for the LLM endpoint (optional: the pipeline degrades to bandit-only results without it).

```powershell
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

`requirements.txt` contains the runtime and API dependencies only. The Streamlit UI needs the extra packages in `requirements-streamlit.txt`:

```powershell
venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-streamlit.txt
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
| `repo_agent.py` | Fetches a PR diff and changed files from the GitHub API for a PR URL, or parses a local `.diff` file. Downloads PR head files into the runtime cache folder under `/tmp` (or the OS temp folder on Windows) so local tools can scan them. |
| `review_agent.py` | Sends the diff to the LLM and turns its JSON answer into findings. |
| `security_agent.py` | Runs bandit on changed files that exist locally, then asks the LLM to label each hit real or false positive with confidence 0 to 1. Also performs the low-confidence recheck. |
| `testing_agent.py` | Runs pytest in the target folder with a 60 second timeout. |
| `risk_agent.py` | Computes the 0 to 100 score from finding severity, auth or payment files touched, tests changed and diff size, with a breakdown. Routes the feedback loop. |
| `report_agent.py` | Renders the Markdown report. |
| `graph.py` | LangGraph wiring and the `analyze()` helper. |
| `llm.py` | OpenAI-compatible client: env config, disk cache under `/tmp` (or the OS temp folder on Windows), retries, JSON extraction. |
| `main.py` | CLI entry point. |
| `app.py` | Streamlit UI. |
| `eval.py` | Evaluation against `eval_data/`, writes `results.md`. |
| `api.py` | FastAPI backend: single-request streaming analysis (one SSE `agent` event per finished agent, then one `result` event, then `done`), static frontend from `public/`, safety limits, recorded demo replay. |
| `index.py` | Vercel entry point: `from api import app`. |
| `public/` | Review workbench frontend (`index.html`, `style.css`, `app.js`); served statically by Vercel and mounted by FastAPI for local dev. No frameworks and no build step. |
| `demo_result.json` | Recorded full result for the built-in demo (`demo_repo/sample_pr.diff`), produced once by the real graph on 2026-12-19. Replayed by the API demo; no secrets, only the demo repo's planted fake password and findings about it. |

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

Web UI (PR URL box, `.diff` upload, Run analysis, Load demo, per-agent status lines, changed files with findings on the left, risk score and breakdown plus agent trace on the right). Install the extra Streamlit packages first:

```powershell
venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-streamlit.txt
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

Web API and review workbench (FastAPI + static frontend, no build step):

```powershell
venv\Scripts\python.exe -m uvicorn index:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/`. The page accepts a GitHub pull request URL (`https://github.com/owner/repo/pull/123`), a `.diff` upload (500 KB limit) or the built-in demo, and shows the diff with findings, the risk score and breakdown, and the agent trace live over Server-Sent Events. `public/` is served statically by Vercel; FastAPI mounts the same folder at `/` for local dev, serving `public/index.html`, `/style.css` and `/app.js`.

`POST /api/analyze` runs the whole graph inside the request and returns `text/event-stream` directly; there are no background jobs, no job store and no `/api/jobs` endpoints. For each finished agent it sends one `agent` event (the trace entry: `agent`, `tool`, `duration_ms`, `summary`, `status`, `recheck`), then one `result` event with the full result JSON (`source`, `files`, `diff_lines`, `stats`, `findings`, `test_result`, `risk_score`, `risk_label`, `risk_breakdown`, `trace`, `warnings`, `report_markdown`, `recorded_at`), then `done`. On failure or timeout inside the stream it sends one `error` event with `{"message": "..."}`. Pre-stream errors (invalid URL, oversized diff, rate limit) are plain JSON `{"error": "..."}` with status 400, 413 or 429. The frontend reads the stream with `fetch()` and a `ReadableStream` (EventSource cannot POST), shows trace rows live and errors in the existing error strip, and builds the **Download report (.md)** link client-side from `report_markdown` as a Blob, so no server state is needed.

**Load demo** is instant and does not call the LLM or run pytest. `POST /api/analyze` with `{"demo": true}` replays the recorded run in `demo_result.json`: the recorded trace entries are replayed as `agent` events with a 400 ms delay between events (about 3.2 s for all nine events), then one `result` event carries the recorded JSON including `recorded_at`, then `done`. The UI shows the plain muted line `Demo result from a recorded run on 2026-12-19` below the input. `demo_result.json` was recorded once with the real graph (risk score 86, 8 findings, one re-check; `recorded_at` `2026-12-19`) and contains no secrets. PR URL and `.diff` upload inputs still run the real pipeline, including the LLM when it is configured.

API endpoints:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz` | Health check: `{"ok": true}`. |
| `POST` | `/api/analyze` | JSON `{"pr_url": "..."}` or `{"demo": true}`, or multipart `.diff` in the `file` field. Returns `text/event-stream`: one `agent` event per finished agent (`agent`, `tool`, `duration_ms`, `summary`, `status`, `recheck`), one `result` event with the full result JSON, then `done`; or one `error` event `{"message": "..."}` on failure or timeout. Pre-stream errors are JSON `{"error": "..."}` with status 400 (bad input), 413 (diff over 500 KB) or 429 (rate limit). `{"demo": true}` replays `demo_result.json` with no LLM call. |
| `GET` | `/`, `/style.css`, `/app.js` | Static review workbench from `public/` (served by Vercel statically and by FastAPI locally). |

Public-instance limits enforced by `api.py`: only `https://github.com/{owner}/{repo}/pull/{number}` URLs, 500 KB maximum diff, 5 analyses per client IP per hour as a best-effort in-memory limit (per worker/instance; not shared between serverless instances), and a hard 240 second request timeout that ends the stream with an `error` event (`Analysis timed out after 240 seconds.`). Submitted pull requests and uploads are never executed: pytest is not run through the API, and the trace records `not run: submitted code is never executed on this server` for those inputs. The built-in demo replays a recorded result (`demo_result.json`), so no code runs for it either; only the one-time recording of that file, the CLI and the Streamlit demo run `demo_repo`'s test. If the language model fails, the analysis degrades to static analysis only and the result carries the warning `Language model unavailable: showing static analysis only.`

## Deployment

Not deployed yet. Start command (local):

```powershell
venv\Scripts\python.exe -m uvicorn index:app --host 0.0.0.0 --port 8000
```

On a host that injects `$PORT`:

```bash
uvicorn index:app --host 0.0.0.0 --port $PORT
```

Environment variables the host must set:

- `LLM_BASE_URL`: OpenAI-compatible base URL
- `LLM_API_KEY`: API key
- `MODEL_NAME`: model name

Optional: `GITHUB_TOKEN` for private repositories or higher GitHub API limits. Environment variables take precedence over `.env`, which is git-ignored and should not exist on the host; set the values as host secrets. Run a single uvicorn worker: the best-effort rate-limit counters live in memory per worker/instance. `public/` is served statically on Vercel and mounted by FastAPI locally, so there is no frontend build step, and `demo_result.json` must be present next to `api.py` for the demo (it is committed with the repo; if missing or unreadable, demo requests return HTTP 503 `Demo result is not available on this server.`). The demo request does not need the LLM variables; PR URL and upload analyses still do. See `DEPLOY_NOTES.md` for details, including the note that free LLM models are rate limited.

For Hugging Face Spaces (Docker SDK, free CPU, port 7860), the repo includes `Dockerfile`, `.dockerignore` and the Space metadata block at the top of this README; see the Hugging Face Spaces section in `DEPLOY_NOTES.md` for the secret (`LLM_API_KEY`), variables (`LLM_BASE_URL`, `MODEL_NAME`) and runtime paths.

### Vercel

The repo is ready for Vercel (FastAPI framework preset, Python 3.12, Hobby plan with a 300 s maximum request duration).

- **Layout.** `index.py` in the repo root does `from api import app`; `vercel.json` declares `{"functions": {"index.py": {"maxDuration": 300}}}`. The frontend lives in `public/` (`index.html`, `style.css`, `app.js`) so Vercel serves it statically at the site root; FastAPI mounts the same `public/` folder at `/` for local development. `.vercelignore` keeps `venv/`, `.git/`, `.env*`, `.cache/`, `__pycache__/`, `eval_data/`, `results.md` and other non-runtime files out of the deployment.
- **Environment variables (Vercel Project Settings):** `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_NAME`; optional `GITHUB_TOKEN`. Do not commit `.env`. The built-in **Load demo** works without them.
- **Streaming request.** `POST /api/analyze` runs the full graph inside the request and streams `text/event-stream` (one `agent` event per finished trace entry, then one `result` event, then `done`). No background threads, no in-memory job store and no `GET /api/jobs` endpoints. A hard 240 second timeout (under the 300 s function limit) ends the stream with an `error` event: `Analysis timed out after 240 seconds.`
- **Writes.** Every runtime write goes under `/tmp`: `/tmp/gitdefender-cache` holds the LLM cache, downloaded PR files and the upload scan folder; bandit and pytest run through `sys.executable -m` with `TMPDIR=/tmp`, `-B`/`PYTHONDONTWRITEBYTECODE=1` and pytest `-p no:cacheprovider`, so nothing writes into the project directory. `/tmp` is ephemeral on Vercel.
- **Rate limit.** 5 analyses per client IP per hour is best-effort and in memory per instance; separate serverless instances do not share counters.
- **Requirements.** `requirements.txt` is lean (FastAPI, uvicorn, python-multipart, LangGraph, OpenAI, Pydantic, requests, python-dotenv, bandit, pytest, pinned); `requirements-streamlit.txt` adds Streamlit for `app.py` only. See the Vercel section in `DEPLOY_NOTES.md`.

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
- Through the API, submitted pull requests and uploads never run pytest; only the built-in demo runs its test. See `FRONTEND_DONE.md` for the verification record of the API and frontend.
- Risk scores and LLM confidence values are heuristics, not proof of a vulnerability.
