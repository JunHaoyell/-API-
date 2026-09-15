"""Compare generic retry behavior with outcome-aware routing."""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.router import OutcomeRouter


CORPUS = Path("benchmarks/outcome-routing-policy.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["generic", "outcome-aware"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        if args.mode == "generic":
            action = (
                "complete" if case["outcome"] == "verified"
                else "retry" if case["attempts_remaining"]
                else "stop"
            )
        else:
            action = OutcomeRouter.decide(
                case["outcome"],
                attempts_remaining=case["attempts_remaining"],
                fallback_available=case["fallback_available"],
            ).action
        rows.append({
            **case,
            "actual_action": action,
            "passed": action == case["expected_action"],
        })

    report = {
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "actions": {
            action: sum(row["actual_action"] == action for row in rows)
            for action in sorted({row["actual_action"] for row in rows})
        },
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in report.items() if key != "results"}))


if __name__ == "__main__":
    main()
