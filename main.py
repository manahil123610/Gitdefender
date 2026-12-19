"""Command line: python main.py <github-pr-url | path-to.diff>"""
import sys

from graph import stream


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python main.py <github-pr-url | path-to.diff>", file=sys.stderr)
        return 2
    result = None
    try:
        for kind, data in stream(source=sys.argv[1]):
            if kind == "agent":
                print(f"[{data['agent']:<17}] {data['tool']:<22} {data['duration_ms']:>6} ms  {data['summary']}",
                      file=sys.stderr)
            else:
                result = data
    except Exception as e:
        print(f"Analysis failed: {e}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(result["report_markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
