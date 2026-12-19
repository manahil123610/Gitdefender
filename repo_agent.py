"""Repository agent: fetch the diff (GitHub PR URL, uploaded text or local file) and parse it."""
import os
import re
from pathlib import Path

import requests

from agent_base import traced

ROOT = Path(__file__).resolve().parent
PR_RE = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)/?$")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MAX_DIFF = 500_000


def parse_diff(diff: str) -> dict:
    """Return {file: [{"n": new_line_or_None, "t": "+|-| ", "x": text}]}."""
    files, cur, lines, i = {}, None, diff.splitlines(), 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("+++ "):
            p = line[4:].split("\t")[0].strip()
            cur = None if p == "/dev/null" else (p[2:] if p.startswith("b/") else p)
            if cur:
                files.setdefault(cur, [])
        m = HUNK.match(line)
        if m and cur:
            new_n = int(m.group(3))
            old_cnt = int(m.group(2)) if m.group(2) is not None else 1
            new_cnt = int(m.group(4)) if m.group(4) is not None else 1
            i += 1
            while i < len(lines) and (old_cnt > 0 or new_cnt > 0):
                t = lines[i]
                if t.startswith("\\"):
                    i += 1
                    continue
                c, x = t[:1], t[1:]
                if c == "+":
                    files[cur].append({"n": new_n, "t": "+", "x": x}); new_n += 1; new_cnt -= 1
                elif c == "-":
                    files[cur].append({"n": None, "t": "-", "x": x}); old_cnt -= 1
                else:
                    files[cur].append({"n": new_n, "t": " ", "x": x}); new_n += 1; old_cnt -= 1; new_cnt -= 1
                i += 1
            continue
        i += 1
    return files


def load_diff(state) -> str:
    if state.diff:
        text = state.diff
    elif os.path.isfile(state.source):
        text = Path(state.source).read_text(encoding="utf-8", errors="replace")
    else:
        m = PR_RE.match(state.source.strip())
        if not m:
            raise ValueError("Source must be a GitHub pull request URL or a .diff file")
        owner, repo, num = m.groups()
        headers = {"Accept": "application/vnd.github.v3.diff", "User-Agent": "gitdefender"}
        if os.getenv("GITHUB_TOKEN"):
            headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
        r = requests.get(f"https://api.github.com/repos/{owner}/{repo}/pulls/{num}", headers=headers, timeout=30)
        if r.status_code == 404:
            raise RuntimeError("Pull request not found (the repository must be public)")
        if r.status_code in (403, 429):
            raise RuntimeError("GitHub API rate limit reached; try again later")
        r.raise_for_status()
        text = r.text
    if len(text.encode("utf-8", errors="ignore")) > MAX_DIFF:
        raise ValueError("Diff is larger than 500 KB")
    if not text.strip():
        raise ValueError("The diff is empty")
    return text


@traced("Repository agent", "github-api / diff-parser", fatal=True)
def run(state):
    diff = load_diff(state)
    parsed = parse_diff(diff)
    if not parsed:
        raise ValueError("No changed files found in the diff")
    added = sum(1 for ls in parsed.values() for l in ls if l["t"] == "+")
    removed = sum(1 for ls in parsed.values() for l in ls if l["t"] == "-")
    sample = ROOT / "sample_pr.diff"
    demo = state.demo or (sample.exists() and diff.strip() == sample.read_text(encoding="utf-8").strip())
    return ({"diff": diff, "files": list(parsed), "diff_lines": parsed, "demo": demo,
             "stats": {"added": added, "removed": removed, "files": len(parsed)}},
            f"{len(parsed)} files changed, +{added} / -{removed}")
