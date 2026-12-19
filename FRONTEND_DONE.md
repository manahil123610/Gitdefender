# Gitdefender frontend and API: done checklist

All checks were run on Windows PowerShell from the project folder with `venv\Scripts\python.exe` (Python 3.12.10). `.env` was never read or printed. The work was done alone in one session and nothing was deployed.

Update after the initial Step 8 checks: the API's built-in demo (`{"demo": true}`) now replays `demo_result.json` over SSE with a 400 ms delay between agent events instead of running the graph. The recorded file was produced once with the real graph (risk score 86, 8 findings, re-check row, `recorded_at` 2026-12-19). A Python `requests` script re-verified the replay with a placeholder LLM key (25/25 checks: 9 events, 0.38-0.41 s gaps, 3.19 s total, no LLM/fallback, recorded date preserved; upload still ran the real pipeline and fell back to static analysis with the warning) and with the real key (12/12 checks: upload used the real `llm` tool). Headless Chrome UI checks re-ran at 35/35, including the muted line `Demo result from a recorded run on 2026-12-19` under the input and the line being hidden again on a new run/error. `main.py demo_repo\sample_pr.diff` still exits 0 with score 86, both planted bugs, the passing test and the re-check trace row. The statements below describe the original checks unless noted; see the demo cache section in `DEPLOY_NOTES.md` and `NOTES.md` for the new behavior.

Server used for the checks (started in the background, stopped afterwards):

```powershell
venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

The API checks used a temporary Python script with `requests` (not curl); the UI checks used headless Chrome over the DevTools protocol. Test scripts live in the session temp folder, not in the repo.

## [x] api.py starts and /healthz works

- `uvicorn api:app --host 127.0.0.1 --port 8000` started with `Application startup complete.` and `Uvicorn running on http://127.0.0.1:8000`.
- `GET /healthz` -> HTTP 200, body `{"ok":true}`.
- A second instance on port 8002 with a placeholder `LLM_API_KEY` also started and returned `{"ok":true}`.

## [x] demo analysis returns both planted bugs, score, breakdown, trace with re-check row

- `POST /api/analyze` with JSON `{"demo": true}` -> HTTP 202 `{"job_id": "..."}`.
- `GET /api/jobs/{id}` after `done`:
  - SQL injection: `| high | review | db.py:16 | 1.00 | SQL injection via string formatting in find_user query |` and `| medium | security | db.py:22 | 0.95 | B608 hardcoded_sql_expressions: Possible SQL injection ... |`.
  - Hardcoded password: `| high | review | db.py:4 | 1.00 | Hardcoded admin password in database module |` and `| low | security | db.py:4 | 0.85 | B105 hardcoded_password_string: Possible hardcoded password: 'Summer2024!' ... |`.
  - `risk_score` 86, label `High risk`.
  - `risk_breakdown` rows with factor / points / max: Findings severity 45/45, Auth or payment files touched 20/20, No tests changed 15/15, Diff size 6/15.
  - `trace` contains 9 events (repo, review, security, testing, risk scoring, risk feedback, security llm-recheck, risk scoring, report) and the re-check row: agent `risk`, tool `feedback`, summary `1 finding(s) below 0.6 confidence: security at tokens.py:10 (0.50); sending back to security (recheck 1 of 1)`, `recheck: true`.
  - `tests` is `{status: "passed", summary: "1 passed in 0.0Xs"}`. `warnings` is `[]`.
  - `files` has 3 entries (`app.py` 27 lines, `db.py` 26 lines, `tokens.py` 11 lines) with parsed old/new line numbers, add/remove/context/hunk rows. All `db.py` findings point at added lines (4, 16, 22 are added lines in the diff).
  - `report_markdown` begins `# Gitdefender report` and includes the findings; `GET /api/jobs/{id}/report.md` returned 200, `text/markdown`, `Content-Disposition: attachment; filename="gitdefender-<id>.md"`, identical to `report_markdown`.
- Browser UI check: after clicking **Load demo**, the score reads 86 /100 High risk, the breakdown has 4 rows with ink bars, `db.py` is selected with 4 finding blocks (both high review findings, B105 low and B608 medium), and the full report is available in the collapsible panel.

## [x] SSE events arrive per agent

- `GET /api/jobs/{id}/events` delivered `event: agent` messages with fields `agent`, `tool`, `duration_ms`, `summary`, `status`, then one `event: done`. Observed sequence for the demo (9 agent events):
  `repo/diff-file`, `review/llm`, `security/bandit+llm`, `testing/pytest`, `risk/scoring`, `risk/feedback`, `security/llm-recheck`, `risk/scoring`, `report/markdown`, then `done`.
- Each message has an `id:` sequence number; `Last-Event-ID` resume support and a 15 s keep-alive are implemented.
- Browser UI check: 2 trace rows were already rendered while the Analyze button still read `Analyzing…` and was disabled, before the job finished; the final trace rendered all 9 rows with `N ms` durations and the indented `re-check 1: low-confidence finding returned to Security agent` row.

## [x] invalid URL, oversized diff and rate limit are rejected with clear messages

- Invalid URLs, all HTTP 400 with detail `Only GitHub pull request URLs are accepted (https://github.com/{owner}/{repo}/pull/{number}).`:
  - `https://evil.example/owner/repo/pull/1` (wrong host)
  - `http://github.com/owner/repo/pull/1` (not https)
  - `https://github.com/owner/repo/pull/1/files` (sub-path)
  - `https://github.com/owner/repo/issues/1` (not a pull URL)
  - `not a url` and empty string
- Oversized upload: a 513,101-byte `.diff` -> HTTP 413 `Diff is too large. The limit is 500 KB.`
- Other upload validation: a `.txt` upload -> HTTP 400 `Only .diff files are accepted.`
- Rate limit: after 5 accepted analyses from 127.0.0.1 (demo, upload, PR URL, 2 more uploads), the 6th request -> HTTP 429 with `detail`: `Rate limit reached: 5 analyses per IP per hour. Try again in 60 minute(s).` and a `Retry-After` header. Rejected invalid requests before those did not consume slots.
- Browser UI check: entering `https://evil.example/a/b/pull/1` and clicking Analyze showed the bordered strip `Analysis failed: Only GitHub pull request URLs are accepted (https://github.com/{owner}/{repo}/pull/{number}).`, with no exclamation marks, and the button returned to `Analyze` enabled.

## [x] submitted PRs and uploads never run tests (trace says so)

- Upload of `demo_repo/sample_pr.diff` as `sample_upload.diff`:
  - `tests` = `{"status": "not_run", "summary": "not run: submitted code is never executed on this server"}`.
  - Trace row: `testing / pytest / 0 ms / not run: submitted code is never executed on this server / done`.
  - The SSE `testing` event carries the same summary.
  - Security trace: `bandit`, `0 bandit hits (app.py: not found locally, skipped; ...)` because uploads are scanned against an empty folder, not server files; no `passed in` pytest output appears anywhere.
- PR URL `https://github.com/gitdefender-check-nonexistent/repo/pull/1` (valid shape, nonexistent repo): job ended in the repo step with `RuntimeError: GitHub API returned HTTP 404 for the PR diff` (HTTP 200 result with `status: "error"`); the streamed `testing` event still said `not run: submitted code is never executed on this server`, and no pytest process ran.
- Code path: PR URL and upload requests set `run_tests` to false, so pytest never starts for them. In the initial build the API demo ran pytest and recorded `1 passed in 0.0Xs`; after the demo cache change the API demo replays that recorded result from `demo_result.json` without starting pytest, and only the CLI/Streamlit demo (and the one-time recording) run the demo test.

## [x] static/index.html, style.css, app.js served; no external JS libraries

- `GET /` -> 200 `text/html`, `GET /static/style.css` -> 200 (14,024 bytes), `GET /static/app.js` -> 200 (19,910 bytes; limit 25 KB).
- HTML contains `header`, `main`, `nav`, `section`, `aside`, the URL input with placeholder `https://github.com/owner/repo/pull/123`, Analyze, Upload .diff, Load demo, the execution note, the empty-state sentence and inline SVG flow diagram, `aria-live="polite"` regions, the Google Fonts link for IBM Plex Serif/Sans/Mono, and only one `<script>` (`/static/app.js`, local). The only external links are the Google Fonts stylesheet and preconnect origins; no external JS library or framework is loaded.
- CSS defines the exact palette from the spec (`--paper #F5F3EE`, `--surface #FBFAF7`, `--ink #1C1B19`, `--muted #6B675F`, `--rule #D8D3C8`, `--accent #1F4D3A`, `--high #B3261E`, `--medium #A15C00`, `--low #4A5A6A`, diff add `#E6F0E4`, diff remove `#F5E3E0`), 15px/1.55 base, 13px/1.5 code, 72px serif score numeral, and `prefers-reduced-motion` handling.
- Headless Chrome UI checks (34/34 passed):
  - Desktop 1440x900: topbar 48px; columns 220 / flexible / 340; independent scroll containers (`overflow-y: auto` on files and right column, `overflow: auto` on diff, body overflow hidden); no horizontal page overflow.
  - Empty state, running state (`Analyzing…`, disabled buttons, live SSE rows), finding headers and borders (`rgb(179, 38, 30)`, `rgb(161, 92, 0)`, `rgb(74, 90, 106)`), add/remove backgrounds (`rgb(230, 240, 228)`, `rgb(245, 227, 224)`), mono 13px code.
  - Keyboard: arrow keys move file focus without selecting, Enter selects; selecting `tokens.py` shows the re-checked 0.90 finding under new line 10.
  - Trace `<details>` collapses and reopens; summary target height 44px; default trace animation is 120ms and is `none` under `prefers-reduced-motion: reduce`.
  - Mobile 390x844: order is input, risk, files, diff, trace; file list is a horizontal scroller; page horizontal overflow 0; buttons 44px.
  - Error strip for an invalid URL; full report and download link appear after completion.
- Fallback UI check (placeholder `LLM_API_KEY` server, 6/6 passed): warning strip `Language model unavailable: showing static analysis only.` (bordered strip below the input); static-analysis findings at confidence 0.50 show `low confidence, re-checked`; score 65 High risk; re-check row still present.
- No gradients, shadows, emojis, stat tiles or external JS were used.

## [x] main.py still works

- Command: `venv\Scripts\python.exe main.py demo_repo\sample_pr.diff` -> exit code 0, stderr 0 bytes.
- Output includes `## Risk score: 86 / 100`, the SQL injection review and B608 security findings, the hardcoded password review and B105 security findings, `Status: passed. 1 passed in 0.0Xs`, the feedback trace rows (`risk | feedback | ... sending back to security (recheck 1 of 1)`, `security | llm-recheck | ... 1 kept, 0 dropped`), and `## Notes` with the feedback loop line.
- Streamlit `app.py` and `eval.py` were not modified; the only shared-code changes are the new `run_tests` field (default true, so existing callers still run pytest) and the early return in `testing_agent.py` when it is false.

## [x] no API key in any committed file

- `.env` is listed in `.gitignore`; `git check-ignore -v .env` confirms it, `git ls-files` does not include `.env`, and only `.env.example` (placeholder values `your-api-key-here`, `your-model-name`) is tracked.
- `git log -p` scan: literal `sk-` matches only `risk-` CSS/HTML class names (`risk-panel`, `risk-section`, `risk-heading`), the placeholder-detection literal `"sk-..."` in `llm.py`, and the mentions in these notes. A regex scan for key-like tokens (the `sk-` prefix followed by 16 or more key characters) and other common provider key prefixes returned no matches in any commit. No key value was ever read, printed or written.

## [x] README.md deployment section and DEPLOY_NOTES.md exist

- `README.md` has a `## Deployment` section with the local start command (`venv\Scripts\python.exe -m uvicorn api:app --host 0.0.0.0 --port 8000`), the host command (`uvicorn api:app --host 0.0.0.0 --port $PORT`), the required environment variables `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL_NAME` (optional `GITHUB_TOKEN`), env-over-.env precedence and the single-worker note. It also documents the web workbench and API endpoints.
- `DEPLOY_NOTES.md` contains the exact start commands, environment variables, Python version (3.12.10 tested; 3.11+ required), install steps, the note that free LLM models are rate limited, and the safety settings/limits.
- `requirements.txt` is pinned to the installed direct versions: `bandit==1.9.4`, `fastapi==0.168.3`, `langgraph==1.3.5`, `openai==3.74.1`, `pydantic==2.14.4`, `pytest==9.2.0`, `python-dotenv==1.2.4`, `python-multipart==0.0.37`, `requests==2.34.2`, `streamlit==1.68.0`, `uvicorn==0.58.0`. `pip install -r requirements.txt` exit code 0; `pip check` reports `No broken requirements found.`

## [x] everything committed

- Part 1 API: commit `ca2efa0` (`Add FastAPI backend with background jobs, SSE events and safety limits`).
- Part 2 frontend: commit `1f7e217` (`Add static review workbench frontend (HTML, CSS, JS)`).
- Part 3 deploy docs and completion record: the final commit (`Step 8 docs: deployment notes, pinned requirements, completion record`), which is HEAD in `git log`.
- `git status --short` is empty after the final commit; `venv/`, `.cache/`, `.env` and other ignored files are not tracked. The test servers on ports 8000 and 8002 were stopped.
