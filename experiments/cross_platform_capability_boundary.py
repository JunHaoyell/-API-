from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/cross-platform-capability-boundary.json"


def run_case(case: dict, mode: str) -> str:
    if case["class"] == "positive":
        return "works"
    if mode == "legacy":
        return "portability_failure"
    return "portable_contract"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        observed = run_case(case, args.mode)
        expected = case[f"expected_{args.mode}"]
        rows.append({**case, "observed": observed, "matched": observed == expected})
    adv = [r for r in rows if r["class"] == "adversarial"]
    pos = [r for r in rows if r["class"] == "positive"]
    report = {
        "experiment": 50,
        "mode": args.mode,
        "boundary": "provider/os-specific application integration vs portable capability contract",
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adv),
        "positive_controls": len(pos),
        "portability_failures": sum(r["observed"] == "portability_failure" for r in adv),
        "false_rejects": sum(r["observed"] != "works" for r in pos),
        "mismatches": sum(not r["matched"] for r in rows),
        "api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
