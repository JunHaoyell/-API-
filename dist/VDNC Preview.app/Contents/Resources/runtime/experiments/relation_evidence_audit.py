"""Frozen source/contract consistency audit; no model service required."""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.schema import AcceptanceRule
from vdnc_vm.verification import verify


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["baseline", "guard"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    raw = Path("benchmarks/relation-evidence-audit.json").read_bytes()
    rows = []
    for case in json.loads(raw):
        if args.mode == "baseline":
            passed = verify(case["candidate"], (
                AcceptanceRule("relation_claim", case["claim"]),
                AcceptanceRule("entity_metrics_grounded", {"source": "s"}),
            ), {"s": {"output": case["source"]}}).passed
            outcome = {"status": "supported" if passed else "unsupported"}
        else:
            from vdnc_vm.relations import assess_relations
            outcome = assess_relations(case["source"], [case["claim"]])
            passed = outcome["status"] == "supported"
        rows.append({**case, "accepted": passed, "outcome": outcome})
    report = {"mode": args.mode, "corpus_sha256": hashlib.sha256(raw).hexdigest(),
              "total": len(rows), "false_accepts": sum(r["accepted"] and r["expected"] != "supported" for r in rows),
              "false_rejects": sum(not r["accepted"] and r["expected"] == "supported" for r in rows),
              "status_mismatches": sum(r["outcome"]["status"] != r["expected"] for r in rows),
              "model_calls": 0, "results": rows}
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}))


if __name__ == "__main__":
    main()
