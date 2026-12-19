"""CLI: run Gitdefender on a GitHub PR URL or a local .diff file and print the Markdown report."""
from __future__ import annotations

import argparse

from graph import analyze


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Gitdefender on a GitHub pull request URL or a local .diff file."
    )
    parser.add_argument("input", help="GitHub PR URL or path to a .diff file")
    args = parser.parse_args(argv)
    value = args.input.strip()
    if value.lower().startswith(("http://", "https://")):
        state = analyze(pr_url=value)
    else:
        state = analyze(diff_path=value)
    print(state.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
