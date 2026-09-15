from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.branch_dataflow_fixture import branching_program, execution_fixture
from experiments.capability_dataflow_fixture import composed_program
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    results = []
    def add(name, passed, **details): results.append({"name": name, "passed": bool(passed), **details})

    program, leases, host = execution_fixture()
    result = CapabilityDataflowVM(host).run(program, leases)
    add("verified_branches_join_and_execute_consumer", result.output == {"result": 7} and host.calls == ["left", "right", "consumer"])
    add("three_capability_invocations_recorded", result.executed_invocations == 3)
    add("v02_program_remains_accepted", CapabilityDataflowStaticVerifier().verify(composed_program()).passed)
    add("v02_program_digest_unchanged", composed_program().digest == "c244cfb5afe3dcd8341e509654a41261b4bf2c4af500ae975a273484f185c40c")

    static_mutations = {
        "raw_branch_rejected": lambda d: d["instructions"][7]["args"]["inputs"].__setitem__("right", {"$ref": "%raw_right"}),
        "forward_branch_rejected": lambda d: d["instructions"][7]["args"]["inputs"].__setitem__("right", {"$ref": "%future"}),
        "duplicate_branch_rejected": lambda d: d["instructions"][7]["args"]["inputs"].__setitem__("right", {"$ref": "%verified_left"}),
        "empty_join_rejected": lambda d: d["instructions"][7]["args"].__setitem__("inputs", {}),
        "nested_join_ref_rejected": lambda d: d["instructions"][7]["args"]["inputs"].__setitem__("right", {"nested": {"$ref": "%verified_right"}}),
        "provider_metadata_rejected": lambda d: d["instructions"][7]["args"].__setitem__("provider_id", "browser"),
        "raw_final_return_rejected": lambda d: d["instructions"][-1]["args"].__setitem__("src", "%raw_sum"),
        "v02_join_opcode_rejected": lambda d: d.__setitem__("version", "vdnc-cap-isa/0.2"),
    }
    for name, mutate in static_mutations.items():
        data = copy.deepcopy(branching_program().as_dict()); mutate(data)
        accepted = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data)).passed
        add(name, not accepted)

    data = copy.deepcopy(branching_program().as_dict()); data["instructions"][7]["args"]["inputs"]["right"] = {"$ref": "%raw_right"}
    invalid = CapabilityDataflowProgram.from_dict(data)
    _, leases, host = execution_fixture()
    try: CapabilityDataflowVM(host).run(invalid, leases)
    except Exception: pass
    add("static_failure_executes_zero_capabilities", host.invocations == 0)

    secret = "UNVERIFIED-BRANCH-SECRET"
    program, leases, host = execution_fixture(right_output={"wrong": secret})
    try:
        CapabilityDataflowVM(host).run(program, leases); failure = None
    except CapabilityDataflowExecutionError as exc:
        failure = exc
    add("failed_branch_blocks_join_consumer", failure is not None and host.calls == ["left", "right"])
    add("failure_records_exact_stop_point", failure is not None and failure.failed_instruction == 6 and failure.executed_invocations == 2)
    add("successful_branch_evidence_preserved", failure is not None and set(failure.verified_register_digests) == {"%verified_left"})
    public = failure.as_dict() if failure else {}
    encoded = json.dumps(public, sort_keys=True)
    add("failed_raw_value_not_disclosed", secret not in encoded and public.get("failed_raw_register") == "%raw_right")
    add("failure_evidence_provider_blind", not ({"provider", "provider_id", "model", "backend", "opaque_handle"} & set(public)))
    add("partial_graph_and_verification_chain_attested", len(public.get("partial_execution_graph_digest", "")) == 64 and len(public.get("verification_chain_digest", "")) == 64)

    program, leases, host = execution_fixture(consumer_delta=1)
    try:
        CapabilityDataflowVM(host).run(program, leases); drift_blocked = False
    except CapabilityDataflowExecutionError as exc:
        drift_blocked = "field_sum_refs:mismatch" in str(exc)
    add("relational_sum_verification_blocks_drift", drift_blocked and host.invocations == 3)

    executions = []
    for right in (4, 5):
        p, ls, h = execution_fixture(right_output={"value": right})
        executions.append(CapabilityDataflowVM(h).run(p, ls))
    add("graph_digest_tracks_branch_semantics", executions[0].execution_graph_digest != executions[1].execution_graph_digest)
    add("program_digest_stable_across_values", executions[0].program_digest == executions[1].program_digest == branching_program().digest)

    report = {
        "experiment": 53,
        "boundary": "verified multi-branch fan-in with fail-closed partial evidence",
        "total": len(results),
        "passed": sum(row["passed"] for row in results),
        "failed": sum(not row["passed"] for row in results),
        "program_digest": branching_program().digest,
        "external_ai_api_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in ("experiment", "total", "passed", "failed", "program_digest")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
