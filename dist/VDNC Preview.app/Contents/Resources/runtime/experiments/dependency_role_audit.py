"""Compare capability-name guessing with explicit dependency roles."""
import argparse
import hashlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["capability-heuristic", "typed-edge"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    raw = Path("benchmarks/dependency-role-audit.json").read_bytes()
    rows = []
    for case in json.loads(raw):
        visible = (case["capability"] != "tool.relations"
                   if args.mode == "capability-heuristic" else case["role"] == "data")
        rows.append({**case, "actual_visible": visible, "passed": visible == case["expected_visible"]})
    report = {
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}))


if __name__ == "__main__":
    main()
