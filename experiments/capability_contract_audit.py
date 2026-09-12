"""Compare shallow output matching with full capability contract fingerprints."""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.contracts import CapabilityContract


CORPUS = Path("benchmarks/capability-contract-compatibility.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["output-only", "fingerprint"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        left = CapabilityContract.from_dict(case["left"])
        right = CapabilityContract.from_dict(case["right"])
        compatible = (
            left.output_schema == right.output_schema
            if args.mode == "output-only"
            else left.fingerprint == right.fingerprint
        )
        rows.append({
            **case,
            "left_fingerprint": left.fingerprint,
            "right_fingerprint": right.fingerprint,
            "actual_compatible": compatible,
            "passed": compatible == case["expected_compatible"],
        })

    report = {
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in report.items() if key != "results"}))


if __name__ == "__main__":
    main()
