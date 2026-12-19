# Gitdefender deployment notes

These notes cover what a host needs to run the FastAPI API and the static review workbench.

## Start command

Local (Windows PowerShell, from the project folder):

```powershell
venv\Scripts\python.exe -m uvicorn index:app --host 0.0.0.0 --port 8000
```

On a host that provides `$PORT`:

```bash
uvicorn index:app --host 0.0.0.0 --port $PORT
```

Use one worker process. The only server-side state is the best-effort rate-limit counters in memory, per worker/instance; multiple workers or serverless instances do not share them and a restart clears them. There are no background jobs and no in-memory job store.

The frontend is plain static HTML, CSS and JavaScript in `public/` (`index.html`, `style.css`, `app.js`). On Vercel it is served statically at the site root; for local dev FastAPI mounts `public/` at `/`, serving `/`, `/style.css` and `/app.js`. There is no build step, no npm and no external JavaScript library. Only the Google Fonts stylesheet is loaded from another origin, with local fallback fonts.

`demo_result.json` must be deployed next to `api.py` (it is committed in the repo root). It holds the full result for the built-in demo (`sample_pr.diff`), recorded once with the real graph on 2026-12-19 (`risk_score` 80, 5 findings, 6 trace entries, `test_result` passed, `recorded_at` `2026-12-19`); it contains no secrets. `api.py` reads it from disk on every demo request. If it is missing, demo requests fall back to a live demo run.

Health check: `GET /healthz` returns `{"ok": true}`.

## Vercel

The repo is ready for Vercel (FastAPI framework preset, Python 3.12, Hobby plan with a 300 s maximum request duration).

- **Layout.** `index.py` in the repo root does `from api import app` so Vercel finds the FastAPI app. `vercel.json` sets `maxDuration` 300 for `index.py`. The frontend files are in `public/` (`index.html`, `style.css`, `app.js`), which Vercel serves statically at the site root; FastAPI mounts the same folder for local development. `.vercelignore` excludes `venv/`, `.git/`, `.env*`, `.cache/`, `__pycache__/` and other non-runtime files.
- **Environment variables (Vercel Project Settings -> Environment Variables):** `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_NAME`; optional `GITHUB_TOKEN`. Do not commit `.env`; set values in the Vercel dashboard. The recorded demo replay works without them.
- **Single-request streaming.** `POST /api/analyze` runs the whole graph inside the request and returns `text/event-stream` directly: one `agent` event per finished trace entry (`agent`, `tool`, `duration_ms`, `summary`, `status`, `recheck`), then one `result` event with the full result JSON (`source`, `files`, `diff_lines`, `stats`, `findings`, `test_result`, `risk_score`, `risk_label`, `risk_breakdown`, `trace`, `warnings`, `report_markdown`, `recorded_at` for the demo), then `done`. On failure inside the stream it emits one `error` event `{"message": "..."}`; pre-stream errors are JSON `{"error": "..."}` with status 400, 413 or 429. There are no background threads, no in-memory job store and no `GET /api/jobs` endpoints. The frontend uses `fetch()` with a `ReadableStream` to parse the SSE text (EventSource cannot POST), shows trace rows live, shows errors in the existing error strip, and builds the **Download report (.md)** link client-side from `report_markdown` with a Blob.
- **Timeout.** The API stops the stream with an `error` event (`The analysis exceeded the 4 minute limit`) once 240 seconds have passed, below Vercel's 300 second Hobby limit.
- **Runtime writes.** Runtime writes go to the OS temp directory, not the project directory. The LLM cache uses `CACHE_DIR` if set, otherwise `<temp>/gitdefender-cache` (`/tmp/gitdefender-cache` on Linux/Vercel/Docker, the OS temp folder on Windows). Bandit reconstructs changed Python files in a temporary directory. The testing agent runs pytest only for the built-in demo with `PYTHONDONTWRITEBYTECODE=1` and `-p no:cacheprovider`, so no bytecode or `.pytest_cache` is written. `/tmp` is ephemeral on Vercel.
- **Rate limit.** 5 real analyses per client IP per hour, best effort and in memory per instance; serverless instances do not share counters and cold starts reset them. Recorded demo replay is exempt.
- **Requirements.** `requirements.txt` is lean and pinned for deployment (fastapi, uvicorn, python-multipart, langgraph, pydantic, requests, python-dotenv, bandit, pytest). No Streamlit dependency is needed.
- **Demo.** `POST /api/analyze` with `{"demo": true}` replays the committed `demo_result.json` with a 400 ms delay before each agent event; no LLM call and no code execution. The UI shows the muted line `Demo result from a recorded run on <recorded_at>`.

## Hugging Face Spaces

The repo is ready for a Hugging Face Space using the **Docker** SDK on the free CPU tier. The YAML block at the top of `README.md` declares `sdk: docker` and `app_port: 7860`.

- **Image.** `Dockerfile` starts from `python:3.12-slim`, creates non-root user `user` with uid 1000, sets `HOME=/home/user` and `WORKDIR /home/user/app`, installs `requirements.txt` with `pip install --no-cache-dir -r requirements.txt`, then copies the project with `--chown=user` (including `public/`, `index.py`, `demo_repo/`, `sample_pr.diff` and `demo_result.json`). It exposes port `7860` and runs `uvicorn api:app --host 0.0.0.0 --port 7860`. `.dockerignore` keeps `venv/`, `.git/`, `.env`, `.cache/`, `__pycache__/`, `*.pyc` and other non-runtime files out of the image.
- **Port.** The Space must listen on port **7860** (already set by `EXPOSE 7860`, the `CMD`, and `app_port: 7860`). Health check: `GET /healthz` returns `{"ok": true}`.
- **Secrets and variables (Space settings).** In the Space's *Settings -> Variables and secrets*:
  - Secret: `LLM_API_KEY` (required for PR URL and upload analyses; optional `GITHUB_TOKEN` raises GitHub limits and allows private repositories).
  - Variables: `LLM_BASE_URL` and `MODEL_NAME` (required for PR URL and upload analyses).
  - Do not add `.env` to the Space; set these as Space secrets/variables instead. Environment variables take precedence over `.env`.
  - The built-in **Load demo** replays `demo_result.json` and works without any of these values.
- **Writable paths.** In the container, `CACHE_DIR=/tmp/gitdefender-cache` holds the LLM cache, `TMPDIR=/tmp` covers bandit temporary files, `PYTHONDONTWRITEBYTECODE=1` prevents `__pycache__` in the app directory, and only the rate-limit counters live in memory. Nothing writes into `/home/user/app` at runtime, so the app directory can be read-only. `/tmp` is ephemeral.
- **Local Docker smoke test (if Docker is available).** `docker build -t gitdefender .` then `docker run --rm -p 7860:7860 -e LLM_API_KEY=... -e LLM_BASE_URL=... -e MODEL_NAME=... gitdefender`, open `http://localhost:7860/`, check `GET /healthz`, and run **Load demo** (the demo needs no LLM values).

## Environment variables

Set these on the host (for example as service secrets):

- `LLM_BASE_URL`: OpenAI-compatible base URL (defaults to OpenRouter in `llm.py` if unset).
- `LLM_API_KEY`: API key. Without it, review uses static rules and security returns bandit/secret-scan findings with warnings.
- `MODEL_NAME`: model name.
- `GITHUB_TOKEN` (optional): GitHub token for private repositories or higher API rate limits.
- `CACHE_DIR` (optional): override the LLM response cache folder.

Configuration values are never printed or logged. `.env` is git-ignored.

## LLM behavior and limits

`llm.py` caches successful responses in `<CACHE_DIR or temp>/gitdefender-cache` keyed by model, system prompt and prompt. It retries failed or rate-limited calls up to 3 times, waiting 8, 20 and 40 seconds. When the model is unavailable, review falls back to static rules and security keeps bandit/secret-scan findings, adding warning lines to the result. Free LLM models can be slow or throttled; real analyses may take longer, while the recorded demo needs no LLM call.

Submitted pull requests and uploads are never executed. `testing_agent.py` records `not run: submitted code is never executed on this server` unless the input is the built-in demo (`demo_repo/`). Secrets and environment values are not included in API responses.
