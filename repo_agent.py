"""Repo agent: load a PR diff (GitHub URL or local .diff file) and list changed files."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

import requests

from runtime_paths import cache_dir
from state import FileChange, GitState, TraceEvent

PR_URL_RE = re.compile(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)")
DIFF_HEADER_RE = re.compile(r"^diff --git a/(.*?) b/(.*?)\s*$")


def parse_pr_url(url: str) -> tuple[str, str, str]:
    match = PR_URL_RE.search(url or "")
    if not match:
        raise ValueError("not a GitHub pull request URL (expected github.com/<owner>/<repo>/pull/<number>)")
    return match.group(1), match.group(2), match.group(3)


def _github_headers(accept: str) -> dict[str, str]:
    headers = {"Accept": accept, "User-Agent": "gitdefender"}
    token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def parse_diff(diff_text: str) -> list[FileChange]:
    """Parse a unified git diff into per-file change records."""
    changes: list[FileChange] = []
    current: FileChange | None = None
    for raw_line in (diff_text or "").splitlines():
        header = DIFF_HEADER_RE.match(raw_line)
        if header:
            a_path, b_path = header.group(1), header.group(2)
            if b_path == "/dev/null":
                current = FileChange(path=a_path, status="removed")
            elif a_path == "/dev/null":
                current = FileChange(path=b_path, status="added")
            else:
                current = FileChange(path=b_path, status="modified")
            changes.append(current)
            continue
        if current is None:
            continue
        if raw_line.startswith("new file mode"):
            current.status = "added"
        elif raw_line.startswith("deleted file mode"):
            current.status = "removed"
        elif raw_line.startswith("rename to "):
            current.status = "renamed"
            current.path = raw_line[len("rename to "):].strip()
        elif raw_line.startswith("Binary files ") or raw_line.startswith("GIT binary patch"):
            current.binary = True
            current.skipped_reason = "binary"
        elif raw_line.startswith("+++ ") or raw_line.startswith("--- "):
            continue
        elif raw_line.startswith("+"):
            current.added_lines += 1
        elif raw_line.startswith("-"):
            current.removed_lines += 1
    return changes


def _download_pr_files(
    owner: str, repo: str, sha: str, changes: list[FileChange], dest: Path
) -> None:
    """Download changed files at the PR head so bandit and pytest have local copies."""
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    for change in changes:
        if change.binary or change.status == "removed":
            continue
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{sha}/{change.path}"
        try:
            response = requests.get(url, headers=_github_headers("application/vnd.github.raw"), timeout=30)
        except requests.RequestException:
            continue
        if response.status_code != 200:
            continue
        target = (root / change.path).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            continue  # ignore paths that escape the cache folder
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(response.content)


def fetch_github_pr(url: str) -> tuple[str, list[FileChange], str]:
    """Return (diff_text, changed_files, local target folder) for a GitHub PR URL."""
    owner, repo, number = parse_pr_url(url)
    api = f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}"
    diff_response = requests.get(api, headers=_github_headers("application/vnd.github.v3.diff"), timeout=30)
    if diff_response.status_code != 200:
        raise RuntimeError(f"GitHub API returned HTTP {diff_response.status_code} for the PR diff")
    diff_text = diff_response.text
    changes = parse_diff(diff_text)
    meta_response = requests.get(api, headers=_github_headers("application/vnd.github+json"), timeout=30)
    if meta_response.status_code != 200:
        raise RuntimeError(f"GitHub API returned HTTP {meta_response.status_code} for PR metadata")
    sha = (meta_response.json().get("head") or {}).get("sha") or ""
    dest = cache_dir() / f"pr_{owner}_{repo}_{number}"
    if sha:
        _download_pr_files(owner, repo, sha, changes, dest)
    return diff_text, changes, str(dest)


def _as_state(state: GitState | dict) -> GitState:
    return state if isinstance(state, GitState) else GitState.model_validate(state)


def repo_node(state: GitState | dict) -> dict:
    state = _as_state(state)
    started = time.perf_counter()
    tool = "diff-file"
    try:
        if state.pr_url:
            tool = "github-api"
            diff_text, changes, target_root = fetch_github_pr(state.pr_url)
            source = state.pr_url
        elif state.diff_text:
            diff_text = state.diff_text
            changes = parse_diff(diff_text)
            target_root = state.target_root or os.getcwd()
            source = state.source or "uploaded diff"
        elif state.diff_path:
            path = Path(state.diff_path)
            if not path.is_file():
                raise FileNotFoundError(f"diff file not found: {state.diff_path}")
            diff_text = path.read_text(encoding="utf-8", errors="replace")
            changes = parse_diff(diff_text)
            target_root = state.target_root or str(path.resolve().parent)
            source = state.diff_path
        else:
            raise ValueError("no PR URL, diff file, or diff text was provided")
    except Exception as exc:
        duration = round(time.perf_counter() - started, 3)
        message = f"{type(exc).__name__}: {exc}"
        event = TraceEvent(agent="repo", tool=tool, duration=duration, summary=f"failed: {message}")
        return {
            "source": state.source or state.pr_url or state.diff_path,
            "errors": state.errors + [f"repo: {message}"],
            "trace": state.trace + [event],
        }

    added = sum(c.added_lines for c in changes)
    removed = sum(c.removed_lines for c in changes)
    binary = [c for c in changes if c.binary]
    summary = f"{len(changes)} file(s) changed, {added} added, {removed} removed"
    if binary:
        summary += f"; {len(binary)} file(s) skipped: binary"
    duration = round(time.perf_counter() - started, 3)
    event = TraceEvent(agent="repo", tool=tool, duration=duration, summary=summary)
    return {
        "source": source,
        "diff_text": diff_text,
        "changed_files": changes,
        "target_root": target_root,
        "trace": state.trace + [event],
    }
