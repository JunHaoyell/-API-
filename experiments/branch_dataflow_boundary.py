from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.branch_dataflow_fixture import branching_program
from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier


CASES = [
    ("raw_branch_into_join", False),
    ("unknown_forward_branch", False),
    ("duplicate_branch_alias", False),
    ("empty_join", False),
    ("nested_join_ref", False),
    ("provider_metadata", False),
    ("vendor_join_opcode", False),
    ("raw_return", False),
    ("valid_two_branch_join", True),
    ("v02_backward_compatibility", True),
]


def mutate(name: str):
    if name == "v02_backward_compatibility":
        from experiments.capability_dataflow_fixture import composed_program
        return composed_program().as_dict()
    data = copy.deepcopy(branching_program().as_dict())
    join = data["instructions"][7]
    if name == "raw_branch_into_join":
        join["args"]["inputs"]["right"] = {"$ref": "%raw_right"}
    elif name == "unknown_forward_branch":
        join["args"]["inputs"]["right"] = {"$ref": "%future"}
    elif name == "duplicate_branch_alias":
        join["args"]["inputs"]["right"] = {"$ref": "%verified_left"}
    elif name == "empty_join":
        join["args"]["inputs"] = {}
    elif name == "nested_join_ref":
        join["args"]["inputs"]["right"] = {"nested": {"$ref": "%verified_right"}}
    elif name == "provider_metadata":
        join["args"]["provider_id"] = "browser"
    elif name == "vendor_join_opcode":
        join["op"] = "browser.neural.join"
    elif name == "raw_return":
        data["instructions"][-1]["args"]["src"] = "%raw_sum"
    return data


def hardened_accepts(name: str) -> bool:
    try:
        program = CapabilityDataflowProgram.from_dict(mutate(name))
    except CapabilityDataflowError:
        return False
    return CapabilityDataflowStaticVerifier().verify(program).passed


def legacy_accepts(name: str) -> bool:
    # A naive fan-in scheduler treats register presence as readiness and has no taint gate.
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    rows = []
    for name, expected in CASES:
        observed = legacy_accepts(name) if args.mode == "legacy" else hardened_accepts(name)
        rows.append({"case": name, "expected_accept": expected, "observed_accept": observed, "passed": observed == expected})
    report = {
        "experiment": 53,
        "mode": args.mode,
        "boundary": "register-presence fan-in vs verification-gated branch join",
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
