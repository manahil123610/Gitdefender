"""Record one REAL run of the demo (with your LLM key) so 'Load demo' replays it instantly.
Usage: python record_demo.py        (refuses to save a run where the model was unavailable)"""
import datetime
import json
import sys
from pathlib import Path

from graph import stream

ROOT = Path(__file__).resolve().parent
result = None
for kind, data in stream(source="sample_pr.diff", diff=(ROOT / "sample_pr.diff").read_text(encoding="utf-8"), demo=True):
    if kind == "agent":
        print(f"{data['agent']}: {data['summary']}")
    else:
        result = data
if result["warnings"] and "--force" not in sys.argv:
    print("Not saved: this run had warnings:", *result["warnings"], sep="\n  ")
    print("Check your .env key, or use --force to save anyway.")
    sys.exit(1)
result["recorded_at"] = datetime.date.today().isoformat()
(ROOT / "demo_result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
print("Saved demo_result.json")
