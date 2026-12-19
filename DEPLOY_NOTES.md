# Gitdefender deployment notes

Not deployed yet. These notes cover what a host needs to run the FastAPI API and the static review workbench.

## Start command

Local (Windows PowerShell, from the project folder):

```powershell
venv\Scripts\python.exe -m uvicorn api:app --host 0.0.0.0 --port 8000
```

On a host that provides `$PORT`:

```bash
uvicorn api:app --host 0.0.0.0 --port $PORT
```

Use one worker process. Background jobs, job results, the SSE streams and the rate-limit counters are held in memory; multiple workers would not share them and a restart clears them.

The frontend is plain static HTML, CSS and JavaScript in `static/`. FastAPI serves it at `/`, `/static/style.css` and `/static/app.js`. There is no build step, no npm and no external JavaScript library. Only the Google Fonts stylesheet is loaded from another origin, with local fallback fonts.

Health check: `GET /healthz` returns `{"ok": true}`.

## Environment variables

Set these on the host (for example as service secrets). Nothing else is required:

| Variable | Required | Meaning |
|---|---|---|
| `LLM_BASE_URL` | Yes | OpenAI-compatible API base URL, for example `https://api.openai.com/v1`. |
| `LLM_API_KEY` | Yes | API key for that endpoint. |
| `MODEL_NAME` | Yes | Model name understood by that endpoint. |

Optional: `GITHUB_TOKEN` raises GitHub API limits and allows private repositories for `pr_url` analyses.

Environment variables take precedence over `.env`. `.env` is git-ignored and intended for local development only; do not commit it or bake it into an image. Given `api.py`'s `load_dotenv(dotenv_path=..., override=False)` and `llm.py`'s default `load_dotenv()`, values already present in the process environment are kept. Configuration values are never returned by the API or written to logs.

If the model is unreachable or the key is missing, the analysis still completes with static-analysis-only results (bandit and the rest of the graph) and returns the warning `Language model unavailable: showing static analysis only.`

## Python version and install

- Tested on Python 3.12.10 (Windows 11, venv). The code requires Python 3.11 or newer (`X | None` type syntax).
- Install: `python -m venv venv` then `venv\Scripts\python.exe -m pip install -r requirements.txt` (on Linux: `python3 -m venv venv` then `venv/bin/pip install -r requirements.txt`).
- `requirements.txt` pins the direct dependencies to the versions installed and tested in the venv.

## Free LLM models are rate limited

Free LLM models are rate limited, often aggressively (HTTP 429) and sometimes slow to answer. `llm.py` retries rate-limit and timeout errors up to 5 attempts in total, waiting 20, 40, 60 and 90 seconds between attempts. One analysis can therefore take several minutes when the model is throttled; the API's own job timeout is 5 minutes, after which the job ends with `Analysis timed out after 5 minutes.` Successful model responses are cached on disk in `.cache/` (ignored by git), so repeating the demo or the same diff is fast on the same machine. A fresh host starts with an empty cache. For a public deployment, expect throttling with free models; a paid key or a less limited model is more reliable.

## Safety settings in `api.py`

- URL input must match `https://github.com/{owner}/{repo}/pull/{number}`; anything else is rejected with HTTP 400.
- Uploads must be a non-empty `.diff` git unified diff of at most 500 KB (512,000 bytes). Larger uploads get HTTP 413 with `Diff is too large. The limit is 500 KB.` PR diffs over the limit are aborted after fetching.
- Rate limit: 5 accepted analyses per client IP per hour, in memory per process. The 6th returns HTTP 429 with a plain message and `Retry-After`. The client IP is taken from the connection (`request.client.host`); behind a reverse proxy, all clients may share the proxy's address unless uvicorn is configured to trust proxy headers.
- Submitted pull requests and uploads are never executed. `run_tests` is false for those jobs, so the testing agent records `not run: submitted code is never executed on this server` and pytest is not started. Only the built-in demo (`demo_repo/`) runs its test. Uploads are scanned against an empty cache folder, so bandit reads no submitted files from disk; submitted diff text is only sent to the analysis model and rendered as text.
- Secrets and environment values are never included in API responses.
