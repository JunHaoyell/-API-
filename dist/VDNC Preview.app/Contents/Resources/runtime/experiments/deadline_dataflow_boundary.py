from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.deadline_dataflow_fixture import deadline_program
from experiments.parallel_dataflow_fixture import parallel_program
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowStaticVerifier


CASES = [
    ("old_version_deadline", False),
    ("missing_deadline", False),
    ("zero_deadline", False),
    ("boolean_deadline", False),
    ("oversized_deadline", False),
    ("duplicate_destination", False),
    ("sibling_raw_dependency", False),
    ("provider_metadata", False),
    ("valid_deadline_group", True),
    ("v04_backward_compatibility", True),
]


def mutate(name: str):
    if name == "v04_backward_compatibility":
        return parallel_program().as_dict()
    data = copy.deepcopy(deadline_program().as_dict())
    args = data["instructions"][3]["args"]
    if name == "old_version_deadline":
        data["version"] = "vdnc-cap-isa/0.4"
    elif name == "missing_deadline":
        del args["deadline_ms"]
    elif name == "zero_deadline":
        args["deadline_ms"] = 0
    elif name == "boolean_deadline":
        args["deadline_ms"] = True
    elif name == "oversized_deadline":
        args["deadline_ms"] = 600_001
    elif name == "duplicate_destination":
        args["branches"][1]["verified_dst"] = "%verified_left"
    elif name == "sibling_raw_dependency":
        args["branches"][1]["request"]["payload"]["input"] = {"$ref": "%raw_left"}
    elif name == "provider_metadata":
        args["branches"][0]["provider_id"] = "browser"
    return data


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--mode", choices=["legacy", "hardened"], required=True); parser.add_argument("--output", required=True); args = parser.parse_args()
    rows = []
    for name, expected in CASES:
        observed = True if args.mode == "legacy" else CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(mutate(name))).passed
        rows.append({"case": name, "expected_accept": expected, "observed_accept": observed, "passed": observed == expected})
    report = {
        "experiment": 55,
        "mode": args.mode,
        "boundary": "unbounded/stale-result parallelism vs deadline-fenced atomic group",
        "total": len(rows),
        "adversarial": 8,
        "positive_controls": 2,
        "boundary_failures": sum(not row["passed"] for row in rows[:8]),
        "false_rejects": sum(not row["passed"] for row in rows[8:]),
        "external_ai_api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in ("experiment", "mode", "boundary_failures", "false_rejects")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
