from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.branch_dataflow_fixture import branching_program
from experiments.parallel_dataflow_fixture import parallel_program
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowStaticVerifier


CASES = [
    ("old_version_parallel", False),
    ("single_branch_batch", False),
    ("duplicate_branch_name", False),
    ("duplicate_destination", False),
    ("sibling_raw_dependency", False),
    ("lease_as_branch_input", False),
    ("provider_metadata", False),
    ("raw_return", False),
    ("valid_parallel_group", True),
    ("v03_backward_compatibility", True),
]


def mutate(name: str):
    if name == "v03_backward_compatibility":
        return branching_program().as_dict()
    data = copy.deepcopy(parallel_program().as_dict())
    instruction = data["instructions"][3]
    branches = instruction["args"]["branches"]
    if name == "old_version_parallel":
        data["version"] = "vdnc-cap-isa/0.3"
    elif name == "single_branch_batch":
        instruction["args"]["branches"] = branches[:1]
    elif name == "duplicate_branch_name":
        branches[1]["name"] = branches[0]["name"]
    elif name == "duplicate_destination":
        branches[1]["verified_dst"] = branches[0]["verified_dst"]
    elif name == "sibling_raw_dependency":
        branches[1]["request"]["payload"]["input"] = {"$ref": "%raw_left"}
    elif name == "lease_as_branch_input":
        branches[0]["request"]["payload"]["input"] = {"$ref": "%left_lease"}
    elif name == "provider_metadata":
        branches[0]["provider_id"] = "browser"
    elif name == "raw_return":
        data["instructions"][-1]["args"]["src"] = "%raw_left"
    return data


def hardened_accepts(name: str) -> bool:
    program = CapabilityDataflowProgram.from_dict(mutate(name))
    return CapabilityDataflowStaticVerifier().verify(program).passed


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--mode", choices=["legacy", "hardened"], required=True); parser.add_argument("--output", required=True); args = parser.parse_args()
    rows = []
    for name, expected in CASES:
        observed = True if args.mode == "legacy" else hardened_accepts(name)
        rows.append({"case": name, "expected_accept": expected, "observed_accept": observed, "passed": observed == expected})
    report = {
        "experiment": 54,
        "mode": args.mode,
        "boundary": "race-sensitive partial branch publication vs atomic verified parallel group",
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
