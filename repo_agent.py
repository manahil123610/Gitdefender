"""Repository agent: fetch and parse GitHub PR diffs or uploaded files."""

import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from agent_base import traced

ROOT = Path(__file__).resolve().parent
# Override GITHUB_TOKEN from .env without clobbering other explicit env settings.
_ENV_BEFORE = dict(os.environ)
load_dotenv(ROOT / ".env", override=True)
for _key, _value in _ENV_BEFORE.items():
    if _key != "GITHUB_TOKEN":
        os.environ[_key] = _value
del _ENV_BEFORE

PR_RE = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)/?$")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MAX_DIFF = 500_000
TOKEN_401_WARNING = "GITHUB_TOKEN was rejected (401); used unauthenticated access."


def get_github_token() -> str:
    """Return GITHUB_TOKEN without whitespace or surrounding quotes."""
    token = os.getenv("GITHUB_TOKEN", "").strip()
    while len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        token = token[1:-1].strip()
    return token


def token_type(token: str | None = None) -> str:
    """Classify the token without exposing its value."""
    token = get_github_token() if token is None else token
    if not token:
        return "unknown"
    if token.startswith("github_pat_"):
        return "fine-grained"
    if token.startswith(("ghp_", "gho_", "ghu_", "ghs_", "ghr_")):
        return "classic"
    return "unknown"


def github_token_log_line() -> str:
    token = get_github_token()
    state = "yes" if token else "no"
    return (
        f"GITHUB_TOKEN configured: {state} "
        f"({token_type(token)}, {len(token)} characters)"
    )


def github_headers(token: str | None = None) -> dict:
    """Build headers for every GitHub API call; omit auth when no token."""
    token = get_github_token() if token is None else token
    headers = {
        "Accept": "application/vnd.github.v3.diff",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "gitdefender",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _redact(text: str, token: str) -> str:
    return text.replace(token, "[REDACTED]") if token else text


def _github_message(response) -> str:
    message = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            message = str(data.get("message") or "")
    except ValueError:
        pass
    return (message or getattr(response, "reason", "") or "").strip()


def _reset_clock(value) -> str:
    try:
        moment = datetime.fromtimestamp(int(value), timezone.utc)
    except (TypeError, ValueError, OSError):
        return "unknown UTC"
    return moment.strftime("%H:%M UTC")


def _retry_after_seconds(value) -> int:
    raw = str(value or "").strip()
    if raw.isdigit():
        return int(raw)
    try:
        moment = parsedate_to_datetime(raw)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return max(0, int(moment.timestamp() - time.time()))
    except (TypeError, ValueError, OverflowError):
        return 60


def _is_diff_too_large(response) -> bool:
    if response.status_code not in (406, 422):
        return False
    message = _github_message(response).lower()
    mentions_size = any(word in message for word in (
        "too large", "too_large", "exceed", "maximum", "too big",
    ))
    return mentions_size and ("diff" in message or "patch" in message)


def _github_error(response, token: str, authenticated: bool) -> str:
    status = response.status_code
    message = _redact(_github_message(response), token)
    if status == 401:
        return "GitHub token is invalid or expired."
    if status == 403 and response.headers.get("X-RateLimit-Remaining") == "0":
        who = "yes" if authenticated else "no"
        clock = _reset_clock(response.headers.get("X-RateLimit-Reset"))
        return f"GitHub rate limit reached (authenticated: {who}). Resets at {clock}."
    if status == 403:
        return "GitHub denied access: " + (message or "Forbidden")
    if status == 404:
        return "Pull request not found, or the repository is private."
    if _is_diff_too_large(response):
        return "GitHub cannot return a diff this large."
    if status == 429:
        wait = _retry_after_seconds(response.headers.get("Retry-After"))
        return f"GitHub secondary rate limit; retry after {wait} seconds"
    detail = f": {message}" if message else ""
    return f"GitHub API returned HTTP {status}{detail}"


def _github_get(url: str, token: str):
    try:
        return requests.get(url, headers=github_headers(token), timeout=30)
    except requests.RequestException as exc:
        raise RuntimeError(
            f"Could not connect to GitHub: {type(exc).__name__}"
        ) from None


def fetch_github_diff(owner: str, repo: str, number: str, warnings=None) -> str:
    """Fetch a PR diff; retry once without auth if a token gets 401."""
    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}"
    token = get_github_token()
    response = _github_get(url, token)
    authenticated = bool(token)
    if response.status_code == 401 and token:
        if warnings is not None:
            warnings.append(TOKEN_401_WARNING)
        response = _github_get(url, "")
        authenticated = False
    if response.ok:
        return response.text
    raise RuntimeError(_github_error(response, token, authenticated))


def parse_diff(diff: str) -> dict:
    """Return {file: [{"n": new_line_or_None, "t": "+|-| ", "x": text}]}."""
    files, cur, lines, i = {}, None, diff.splitlines(), 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("+++ "):
            path = line[4:].split("\t")[0].strip()
            cur = None if path == "/dev/null" else (
                path[2:] if path.startswith("b/") else path
            )
            if cur:
                files.setdefault(cur, [])
        match = HUNK.match(line)
        if match and cur:
            new_n = int(match.group(3))
            old_cnt = int(match.group(2)) if match.group(2) is not None else 1
            new_cnt = int(match.group(4)) if match.group(4) is not None else 1
            i += 1
            while i < len(lines) and (old_cnt > 0 or new_cnt > 0):
                text = lines[i]
                if text.startswith("\\"):
                    i += 1
                    continue
                change_type, content = text[:1], text[1:]
                if change_type == "+":
                    files[cur].append({"n": new_n, "t": "+", "x": content})
                    new_n += 1
                    new_cnt -= 1
                elif change_type == "-":
                    files[cur].append({"n": None, "t": "-", "x": content})
                    old_cnt -= 1
                else:
                    files[cur].append({"n": new_n, "t": " ", "x": content})
                    new_n += 1
                    old_cnt -= 1
                    new_cnt -= 1
                i += 1
            continue
        i += 1
    return files


def load_diff(state, warnings=None) -> str:
    """Load a diff from the state, a local file, or a GitHub PR URL."""
    if state.diff:
        text = state.diff
    elif os.path.isfile(state.source):
        text = Path(state.source).read_text(encoding="utf-8", errors="replace")
    else:
        match = PR_RE.match(state.source.strip())
        if not match:
            raise ValueError("Source must be a GitHub pull request URL or a .diff file")
        owner, repo, number = match.groups()
        text = fetch_github_diff(owner, repo, number, warnings)
    if len(text.encode("utf-8", errors="ignore")) > MAX_DIFF:
        raise ValueError("Diff is larger than 500 KB")
    if not text.strip():
        raise ValueError("The diff is empty")
    return text


@traced("Repository agent", "github-api / diff-parser", fatal=True)
def run(state):
    warnings = []
    diff = load_diff(state, warnings)
    parsed = parse_diff(diff)
    if not parsed:
        raise ValueError("No changed files found in the diff")
    added = sum(
        1 for lines in parsed.values() for line in lines if line["t"] == "+"
    )
    removed = sum(
        1 for lines in parsed.values() for line in lines if line["t"] == "-"
    )
    sample = ROOT / "sample_pr.diff"
    demo = state.demo or (
        sample.exists() and diff.strip() == sample.read_text(encoding="utf-8").strip()
    )
    update = {
        "diff": diff,
        "files": list(parsed),
        "diff_lines": parsed,
        "demo": demo,
        "stats": {"added": added, "removed": removed, "files": len(parsed)},
        "warnings": warnings,
    }
    return update, f"{len(parsed)} files changed, +{added} / -{removed}"
