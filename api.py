"""FastAPI app. One streaming request runs the whole analysis (works on Vercel: no background threads).

POST /api/analyze  JSON {"pr_url": "..."} | {"demo": true} | multipart field "file" (.diff)
Response: text/event-stream with events:
  agent   data = trace entry {agent, tool, duration_ms, summary, status, recheck}
  result  data = full result object
  error   data = {"message": "..."}
  done    data = {}
"""
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from graph import stream
from repo_agent import MAX_DIFF, PR_RE

ROOT = Path(__file__).resolve().parent
TIMEOUT_S = 240
RATE_LIMIT, RATE_WINDOW = 5, 3600
_hits: dict[str, list[float]] = {}   # best effort: per server instance

app = FastAPI(title="Gitdefender")


def sse(name: str, data) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def rate_limited(request: Request) -> bool:
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
          or (request.client.host if request.client else "unknown"))
    now = time.time()
    recent = [t for t in _hits.get(ip, []) if now - t < RATE_WINDOW]
    if len(recent) >= RATE_LIMIT:
        _hits[ip] = recent
        return True
    recent.append(now)
    _hits[ip] = recent
    return False


def error_response(message: str, status: int = 400):
    return JSONResponse({"error": message}, status_code=status)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/analyze")
async def analyze(request: Request):
    ctype = request.headers.get("content-type", "")
    source, diff, demo = "", "", False
    try:
        if ctype.startswith("multipart/"):
            form = await request.form()
            up = form.get("file")
            if up is None or not hasattr(up, "read"):
                return error_response("Attach a .diff file in the 'file' field")
            raw = await up.read(MAX_DIFF + 1)
            if len(raw) > MAX_DIFF:
                return error_response("Diff is larger than 500 KB", 413)
            diff, source = raw.decode("utf-8", errors="replace"), "uploaded diff"
        else:
            body = await request.json()
            if not isinstance(body, dict):
                return error_response("Request body must be JSON or a multipart upload")
            demo = bool(body.get("demo"))
            source = str(body.get("pr_url", "")).strip()
            if not demo and not PR_RE.match(source):
                return error_response("Enter a pull request URL like https://github.com/owner/repo/pull/123")
    except (ValueError, KeyError):
        return error_response("Request body must be JSON or a multipart upload")

    recorded = ROOT / "demo_result.json"
    replay = demo and recorded.exists()
    if demo:
        source, diff = "demo: sample_pr.diff", (ROOT / "sample_pr.diff").read_text(encoding="utf-8")
    if not replay and rate_limited(request):
        return error_response("Rate limit: 5 analyses per hour per address. Try again later.", 429)

    def events():
        started = time.time()
        try:
            if replay:
                result = json.loads(recorded.read_text(encoding="utf-8"))
                for ev in result["trace"]:
                    time.sleep(0.4)
                    yield sse("agent", ev)
                yield sse("result", result)
            else:
                for kind, data in stream(source=source, diff=diff, demo=demo):
                    if time.time() - started > TIMEOUT_S:
                        raise TimeoutError("The analysis exceeded the 4 minute limit")
                    yield sse(kind, data)
        except Exception as e:
            yield sse("error", {"message": str(e)[:300]})
        yield sse("done", {})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


for _dir in ("public", "static"):          # frontend folder, served last so /api/* wins
    if (ROOT / _dir).is_dir():
        app.mount("/", StaticFiles(directory=ROOT / _dir, html=True), name="site")
        break
