---
title: Gitdefender
sdk: docker
app_port: 7860
pinned: false
---
<img width="941" height="425" alt="Screenshot 2026-12-20 015231" src="https://github.com/user-attachments/assets/6ad0c8ac-7fef-42d6-9541-61edb4271f1c" />
<img width="875" height="418" alt="Screenshot 2026-12-20 015323" src="https://github.com/user-attachments/assets/4ba86102-efcf-4eee-9eb3-0d0dc2efd488" />
<img width="901" height="420" alt="Screenshot 2026-12-20 015423" src="https://github.com/user-attachments/assets/0f6ecd14-dab8-4cc3-a6b6-c77e1f3c62db" />
<img width="892" height="363" alt="Screenshot 2026-12-20 015452" src="https://github.com/user-attachments/assets/99b67d8f-c577-4584-93f6-f9e16019848a" />





# Gitdefender

Multi-agent pull request risk analysis. Six agents share one LangGraph state:

    Repository -> Review + Security + Testing (parallel) -> Risk -> Reporting
                                         ^                    |
                                         +-- re-check <-------+   (findings with confidence < 0.6, one round)

| Agent | File | Tool |
|---|---|---|
| Repository | repo_agent.py | GitHub API / diff parser |
| Review | review_agent.py | LLM (static rules if the model is unavailable) |
| Security | security_agent.py | bandit + secret scan + LLM triage; re-check uses the Review agent's findings |
| Testing | testing_agent.py | pytest, built-in demo only |
| Risk | risk_agent.py | transparent 0-100 score (4 factors) |
| Reporting | report_agent.py | Markdown |

Submitted code is never executed. Tests run only for the built-in demo (`demo_repo/`).

Interfaces: CLI (`main.py`), FastAPI backend with a single-request streaming API (`api.py`, `index.py`), and a static review workbench in `public/` (`index.html`, `style.css`, `app.js`) served by FastAPI locally and statically by Vercel.

## Run locally

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
Copy-Item .env.example .env        # then put your key in .env
venv\Scripts\python.exe main.py sample_pr.diff
venv\Scripts\python.exe -m uvicorn index:app --port 8000
```

Open `http://localhost:8000/` for the review workbench: enter a GitHub pull request URL, upload a `.diff` (500 KB limit) or click **Load demo**. Without a key the app still works in static-analysis mode and shows a warning.

Environment variables: `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_NAME`; optional `GITHUB_TOKEN` (classic token, no scopes) raises the GitHub API limit and allows private repositories. `GITHUB_TOKEN` is read from the project-root `.env` with `override=True`, stripping whitespace and surrounding quotes. Environment variables take precedence over `.env` for the LLM settings; never commit `.env`.

GitHub API failures return specific messages (invalid token, rate limit with reset time, denied access, not found, diff too large, secondary rate limit with retry delay). If an authenticated diff request gets HTTP 401, it retries once without the token and adds `GITHUB_TOKEN was rejected (401); used unauthenticated access.` to the result warnings. The token is never logged or returned. At startup the server logs `GITHUB_TOKEN configured: yes/no (classic/fine-grained/unknown, N characters)`, and `GET /api/diag/github` (localhost only, otherwise 404) returns token presence/type, authentication state and GitHub rate-limit details.

## Record the demo once (so "Load demo" is instant and never fails)

```powershell
venv\Scripts\python.exe record_demo.py        # needs a working key; commit demo_result.json
```

`demo_result.json` is the recorded result (`sample_pr.diff`, recorded 2026-12-19: risk score 80, 5 findings, 6 trace entries, `test_result` passed, `recorded_at` `2026-12-19`). The API replays its trace as SSE `agent` events with a 400 ms delay each, then sends the recorded result and `done`; the demo makes no LLM call and runs no code. The UI shows `Demo result from a recorded run on 2026-12-19`.

## API (single streaming request, works on Vercel)

`POST /api/analyze` with JSON `{"pr_url": "..."}` or `{"demo": true}`, or multipart field `file` (`.diff`).
Response is `text/event-stream`:

    event: agent    data: {agent, tool, duration_ms, summary, status, recheck}
    event: result   data: {source, files, diff_lines, stats, findings, test_result, risk_score,
                           risk_label, risk_breakdown, trace, warnings, report_markdown, recorded_at?}
    event: error    data: {message}
    event: done     data: {}

Errors before streaming starts (bad URL, too large, rate limit) are JSON: `{"error": "..."}` with HTTP 400/413/429.

`GET /healthz` returns `{"ok": true}`. `GET /`, `/style.css` and `/app.js` serve `public/`.

Safety and limits enforced by `api.py`:

- Only `https://github.com/{owner}/{repo}/pull/{number}` URLs are accepted; uploads are capped at 500 KB.
- Submitted pull requests and uploads are never executed: the testing agent records `not run: submitted code is never executed on this server`. Tests run only for the built-in demo (`demo_repo/`).
- Rate limit: 5 real analyses per client IP per hour, best effort and in memory per server instance. Recorded demo replay is exempt.
- The stream ends with an `error` event if the analysis exceeds 240 seconds.

The frontend reads the stream with `fetch()` and a `ReadableStream` (EventSource cannot POST), shows trace rows live, shows errors in the existing error strip, and builds the **Download report (.md)** link client-side from `report_markdown` as a Blob.

## Deploy (Vercel)

Environment variables: `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_NAME`. Optional: `GITHUB_TOKEN`. Framework preset FastAPI, entry file `index.py` (`from api import app`), max duration 300 s in `vercel.json`. Put the frontend in `public/`; Vercel serves it statically at the site root. `.vercelignore` keeps `venv/`, `.git/`, `.env*`, `.cache/`, `__pycache__/` and other non-runtime files out of the deployment. Never commit `.env`.

Runtime writes stay outside the project directory: the LLM cache goes to `CACHE_DIR` or the OS temp folder (`/tmp/gitdefender-cache` on Linux/Vercel/Docker, the OS temp folder on Windows); bandit scans temporary copies; pytest runs only for the built-in demo with bytecode and pytest cache disabled. `/tmp` is ephemeral on Vercel.

## Deploy (Hugging Face Spaces / Docker)

The YAML block at the top of this file declares a Docker Space on port 7860. `Dockerfile` uses `python:3.12-slim`, runs as non-root `user`, installs `requirements.txt`, copies the project and starts `uvicorn api:app --host 0.0.0.0 --port 7860`. All runtime writes go under `/tmp` (`CACHE_DIR=/tmp/gitdefender-cache`, `TMPDIR=/tmp`). Set `LLM_API_KEY` as a Space secret and `LLM_BASE_URL`, `MODEL_NAME` (and optional `GITHUB_TOKEN`) as variables. See `DEPLOY_NOTES.md` for details.

## Demo data

- `sample_pr.diff`: adds `app/auth.py` with a hardcoded admin password and a SQL query built with `%` string formatting.
- `demo_repo/app/auth.py`: the post-PR demo module (with the planted fake password `admin123`).
- `demo_repo/tests/test_auth.py`: two passing pytest tests, run only for the built-in demo.

Risk scores and LLM confidence values are heuristics, not proof of a vulnerability.
