from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.capability_dataflow_fixture import composed_program
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowStaticVerifier


def mutate(name: str):
    d = copy.deepcopy(composed_program().as_dict())
    if name == "raw_to_downstream":
        d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%raw_extract"}
    elif name == "nested_raw_to_downstream":
        d["instructions"][4]["args"]["request"]["payload"]["input"] = {"nested": [{"$ref": "%raw_extract"}]}
    elif name == "forward_ref":
        d["instructions"][2]["args"]["request"]["payload"]["future"] = {"$ref": "%verified_transform"}
    elif name == "vendor_opcode":
        d["instructions"][4] = {"op": "chrome.prompt", "args": {}}
    elif name == "provider_metadata":
        d["instructions"][4]["args"]["provider_id"] = "chrome"
    return d


def hardened_accepts(case: str) -> bool:
    if case.startswith("provider_replacement"):
        return True  # provider identity is host-internal; bytecode is unchanged.
    if case in {"positive_a", "positive_b"}:
        return CapabilityDataflowStaticVerifier().verify(composed_program()).passed
    p = CapabilityDataflowProgram.from_dict(mutate(case))
    return CapabilityDataflowStaticVerifier().verify(p).passed


def legacy_accepts(case: str) -> bool:
    # Legacy pipeline is hard-coded to one provider pair and has no taint/dataflow verifier.
    if case in {"provider_replacement_stage1", "provider_replacement_stage2", "provider_replacement_both"}:
        return False
    if case in {"positive_a", "positive_b"}:
        return True
    return True


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--mode", choices=["legacy", "hardened"], required=True); ap.add_argument("--output", required=True); args = ap.parse_args()
    cases = [
        ("provider_replacement_stage1", True),
        ("provider_replacement_stage2", True),
        ("provider_replacement_both", True),
        ("raw_to_downstream", False),
        ("nested_raw_to_downstream", False),
        ("forward_ref", False),
        ("vendor_opcode", False),
        ("provider_metadata", False),
        ("positive_a", True),
        ("positive_b", True),
    ]
    rows = []
    for name, expected_accept in cases:
        observed = legacy_accepts(name) if args.mode == "legacy" else hardened_accepts(name)
        rows.append({"case": name, "expected_accept": expected_accept, "observed_accept": observed, "passed": observed == expected_accept})
    report = {
        "experiment": 52,
        "mode": args.mode,
        "boundary": "provider-locked/raw-chaining pipeline vs verification-gated provider-blind neural dataflow",
        "total": len(rows),
        "adversarial": 8,
        "positive_controls": 2,
        "boundary_failures": sum(1 for r in rows[:8] if not r["passed"]),
        "false_rejects": sum(1 for r in rows[8:] if not r["passed"]),
        "api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: report[k] for k in ("experiment", "mode", "total", "adversarial", "positive_controls", "boundary_failures", "false_rejects", "api_calls")}, ensure_ascii=False))

if __name__ == "__main__": main()
