# Gitdefender deployment notes

Not deployed yet. These notes cover what a host needs to run the FastAPI API and the static review workbench.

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

`demo_result.json` must be deployed next to `api.py` (it is committed in the repo root). It holds the full result for the built-in demo, recorded once with the real graph on 2026-12-19 (`risk_score` 86, 8 findings, one re-check, `recorded_at` `2026-12-19`) and contains no secrets. `api.py` reads it from disk on every demo request; it is not inlined into the image or cache.

Health check: `GET /healthz` returns `{"ok": true}`.

## Vercel

The repo is ready for Vercel (FastAPI framework preset, Python 3.12, Hobby plan with a 300 s maximum request duration).

- **Layout.** `index.py` in the repo root does `from api import app` so Vercel finds the FastAPI app. `vercel.json` is `{"functions": {"index.py": {"maxDuration": 300}}}`. The frontend files are in `public/` (`index.html`, `style.css`, `app.js`), which Vercel serves statically at the site root; FastAPI mounts the same folder for local development. `.vercelignore` excludes `venv/`, `.git/`, `.env*`, `.cache/`, `__pycache__/`, `eval_data/`, `results.md` and other non-runtime files.
- **Environment variables (Vercel Project Settings -> Environment Variables):** `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_NAME`; optional `GITHUB_TOKEN`. Do not commit `.env`; set values in the Vercel dashboard. The demo replay works without them.
- **Single-request streaming.** `POST /api/analyze` runs the whole graph inside the request and returns `text/event-stream` directly: one `agent` event per finished trace entry (`agent`, `tool`, `duration_ms`, `summary`, `status`, `recheck`), then one `result` event with the full result JSON (`source`, `files`, `diff_lines`, `stats`, `findings`, `test_result`, `risk_score`, `risk_label`, `risk_breakdown`, `trace`, `warnings`, `report_markdown`, `recorded_at`), then `done`. On failure or timeout inside the stream it emits one `error` event `{"message": "..."}`; pre-stream errors are JSON `{"error": "..."}` with status 400, 413 or 429. There are no background threads, no in-memory job store and no `GET /api/jobs` endpoints. The frontend uses `fetch()` with a `ReadableStream` to parse the SSE text (EventSource cannot POST), shows trace rows live, shows errors in the existing error strip, and builds the **Download report (.md)** link client-side from `report_markdown` with a Blob.
- **Timeout.** The hard timeout is 240 seconds, below Vercel's 300 second Hobby limit. It ends the stream with an `error` event carrying `Analysis timed out after 240 seconds.` LLM requests and bandit/pytest subprocess timeouts respect the same deadline.
- **Runtime writes.** Everything written at runtime goes under `/tmp`; nothing writes into the project directory. `runtime_paths.cache_dir()` returns `/tmp/gitdefender-cache` on Linux (including Vercel and Docker) or `GITDEFENDER_CACHE_DIR` when set; that folder holds the LLM response cache, downloaded PR files (`pr_*`) and the empty upload scan folder (`upload_scan_empty`). Bandit and pytest run through `sys.executable -m` (never a PATH command) with `TMPDIR=/tmp` and `-B`/`PYTHONDONTWRITEBYTECODE=1`; pytest also gets `-p no:cacheprovider` so no `.pytest_cache` is written, and `PYTHONDONTWRITEBYTECODE=1` in the container prevents `__pycache__`. `/tmp` is ephemeral on Vercel.
- **Rate limit.** The 5 analyses per client IP per hour limit is best-effort and in memory per instance; serverless instances do not share counters and cold starts reset them.
- **Requirements.** `requirements.txt` is lean and pinned for deployment (fastapi, uvicorn, python-multipart, langgraph, openai, pydantic, requests, python-dotenv, bandit, pytest). Streamlit (only used by `app.py`) is in `requirements-streamlit.txt`.
- **Demo.** `POST /api/analyze` with `{"demo": true}` replays the committed `demo_result.json` with a 400 ms delay between agent events; no LLM call and no code execution. The UI shows the muted line `Demo result from a recorded run on <recorded_at>`.

## Hugging Face Spaces

The repo is ready for a Hugging Face Space using the **Docker** SDK on the free CPU tier. The YAML block at the top of `README.md` declares `sdk: docker` and `app_port: 7860`.

- **Image.** `Dockerfile` starts from `python:3.12-slim`, creates non-root user `user` with uid 1000, sets `HOME=/home/user` and `WORKDIR /home/user/app`, installs `requirements.txt` with `pip install --no-cache-dir -r requirements.txt`, then copies the project with `--chown=user` (including `public/`, `index.py`, `demo_repo/` and its tests, and `demo_result.json`). It exposes port `7860` and runs `uvicorn api:app --host 0.0.0.0 --port 7860`. `.dockerignore` keeps `venv/`, `.git/`, `.env`, `.cache/`, `__pycache__/`, `*.pyc`, `results.md`, `eval_data/` and other non-runtime files out of the image.
- **Port.** The Space must listen on port **7860** (already set by `EXPOSE 7860`, the `CMD`, and `app_port: 7860`). Health check: `GET /healthz` returns `{"ok": true}`.
- **Secrets and variables (Space settings).** In the Space's *Settings -> Variables and secrets*:
  - Secret: `LLM_API_KEY` (required for PR URL and upload analyses; optional `GITHUB_TOKEN` raises GitHub limits and allows private repositories).
  - Variables: `LLM_BASE_URL` and `MODEL_NAME` (required for PR URL and upload analyses).
  - Do not add `.env` to the Space; set these as Space secrets/variables instead. Environment variables take precedence over `.env`.
  - The built-in **Load demo** replays `demo_result.json` and works without any of these values.
- **Writable paths.** In the container all runtime writes go under `/tmp`: `GITDEFENDER_CACHE_DIR=/tmp/gitdefender-cache` holds the LLM cache, downloaded PR files (`pr_*`) and the empty upload scan folder (`upload_scan_empty`). `TMPDIR=/tmp` covers bandit temp files, pytest runs with `-B -p no:cacheprovider` (no cache or bytecode written), `PYTHONDONTWRITEBYTECODE=1` prevents `__pycache__` in the app directory, and only the rate-limit counters live in memory. Nothing writes into `/home/user/app` at runtime, so the app directory can be read-only. `/tmp` is ephemeral: cached LLM answers and rate-limit counters are lost on restart or rebuild.
- **Local Docker smoke test (if Docker is available).** `docker build -t gitdefender .` then `docker run --rm -p 7860:7860 -e LLM_API_KEY=... -e LLM_BASE_URL=... -e MODEL_NAME=... gitdefender`, open `http://localhost:7860/`, check `GET /healthz`, and run **Load demo** (the demo needs no LLM values).

## Demo cache

`POST /api/analyze` with `{"demo": true}` does not run the graph, the LLM or pytest. It replays the recorded trace entries from `demo_result.json` as SSE `agent` events with a 400 ms delay between events (about 3.2 s for the 9 events), then sends one `result` event containing the recorded JSON (including `recorded_at`), then `done`. The UI shows the plain muted line `Demo result from a recorded run on <recorded_at>` below the input strip. This makes **Load demo** work instantly and reliably even when the LLM is down, throttled or the API key is missing. A demo request still counts toward the per-IP rate limit. If `demo_result.json` is missing or unreadable, demo requests return HTTP 503 `Demo result is not available on this server.`; other inputs are unaffected. PR URL and upload inputs still run the real pipeline.

## Environment variables

Set these on the host (for example as service secrets). Nothing else is required:

| Variable | Required | Meaning |
|---|---|---|
| `LLM_BASE_URL` | Yes for PR/upload analyses | OpenAI-compatible API base URL, for example `https://api.openai.com/v1`. |
| `LLM_API_KEY` | Yes for PR/upload analyses | API key for that endpoint. |
| `MODEL_NAME` | Yes for PR/upload analyses | Model name understood by that endpoint. |

Optional: `GITHUB_TOKEN` raises GitHub API limits and allows private repositories for `pr_url` analyses.

The built-in demo replay (`demo_result.json`) needs none of these variables. The variables are still required for real PR URL and upload analyses; without a working model those degrade to static analysis only with the warning strip.

Environment variables take precedence over `.env`. `.env` is git-ignored and intended for local development only; do not commit it or bake it into an image. Given `api.py`'s `load_dotenv(dotenv_path=..., override=False)` and `llm.py`'s default `load_dotenv()`, values already present in the process environment are kept. Configuration values are never returned by the API or written to logs.

If the model is unreachable or the key is missing, the analysis still completes with static-analysis-only results (bandit and the rest of the graph) and returns the warning `Language model unavailable: showing static analysis only.`

## Python version and install

- Tested on Python 3.12.10 (Windows 11, venv). The code requires Python 3.11 or newer (`X | None` type syntax). The Docker image uses the `python:3.12-slim` base image.
- Install: `python -m venv venv` then `venv\Scripts\python.exe -m pip install -r requirements.txt` (on Linux: `python3 -m venv venv` then `venv/bin/pip install -r requirements.txt`). For the Streamlit UI (`app.py`), also install the extra packages: `pip install -r requirements.txt -r requirements-streamlit.txt`.
- `requirements.txt` pins the lean deployment dependencies (fastapi, uvicorn, python-multipart, langgraph, openai, pydantic, requests, python-dotenv, bandit, pytest); `requirements-streamlit.txt` pins Streamlit, which only `app.py` uses.

## Free LLM models are rate limited

Free LLM models are rate limited, often aggressively (HTTP 429) and sometimes slow to answer. `llm.py` retries rate-limit and timeout errors up to 5 attempts in total, waiting 20, 40, 60 and 90 seconds between attempts, and it shortens those waits to respect the API request's deadline. One analysis can therefore take several minutes when the model is throttled; the API's hard request timeout is 240 seconds, after which the stream ends with an `error` event carrying `Analysis timed out after 240 seconds.` Successful model responses are cached on disk in the runtime cache folder: `/tmp/gitdefender-cache` on Linux/Vercel/Docker (ephemeral, or `GITDEFENDER_CACHE_DIR` if set) and the OS temp folder on Windows, so repeating the CLI, Streamlit or uploaded diff is fast on the same machine. A fresh host, container or serverless instance starts with an empty cache. The API's built-in demo does not depend on the model at all: it replays `demo_result.json` and makes no LLM call. For real PR URL and upload analyses on a public deployment, expect throttling with free models; a paid key or a less limited model is more reliable.

## Safety settings in `api.py`

- URL input must match `https://github.com/{owner}/{repo}/pull/{number}`; anything else is rejected with HTTP 400.
- Uploads must be a non-empty `.diff` git unified diff of at most 500 KB (512,000 bytes). Larger uploads get HTTP 413 with `Diff is too large. The limit is 500 KB.` PR diffs over the limit are aborted after fetching.
- Rate limit: 5 accepted analyses per client IP per hour, best-effort in memory per process/instance. The 6th returns HTTP 429 with a plain message and `Retry-After`. On serverless hosts such as Vercel, separate instances do not share counters and cold starts reset them. The client IP is taken from the connection (`request.client.host`); behind a reverse proxy, all clients may share the proxy's address unless uvicorn is configured to trust proxy headers.
- Hard request timeout: 240 seconds, after which the SSE stream emits an `error` event with `Analysis timed out after 240 seconds.` and ends.
- Submitted pull requests and uploads are never executed. `run_tests` is false for those inputs, so the testing agent records `not run: submitted code is never executed on this server` and pytest is not started. The built-in demo replays `demo_result.json`, so no code or test runs for it either; only the one-time recording of that file, the CLI (`main.py`) and the Streamlit app (`app.py`) run `demo_repo/`'s test. Uploads are scanned against an empty cache folder, so bandit reads no submitted files from disk; submitted diff text is only sent to the analysis model and rendered as text.
- Runtime writes stay outside the project directory: LLM cache, downloaded PR files and the upload scan folder use `runtime_paths.cache_dir()` (`/tmp/gitdefender-cache` on Linux/Vercel), bandit and pytest run via `sys.executable -m` with `TMPDIR=/tmp` and bytecode writes disabled, and pytest uses `-p no:cacheprovider`.
- Secrets and environment values are never included in API responses. `demo_result.json` was checked for secret-like patterns and contains none; the only password-like text in it is the demo repo's planted fake password (`Summer2024!` in `demo_repo/db.py`) and the findings that quote it.
