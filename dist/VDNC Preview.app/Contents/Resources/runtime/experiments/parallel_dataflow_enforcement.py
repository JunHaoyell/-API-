from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.branch_dataflow_fixture import branching_program
from experiments.parallel_dataflow_fixture import execution_fixture, parallel_program
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    results = []
    def add(name, passed, **details): results.append({"name": name, "passed": bool(passed), **details})

    program, leases, host = execution_fixture(delays={"left": 0.03, "right": 0.03})
    result = CapabilityDataflowVM(host).run(program, leases)
    add("parallel_branches_execute_and_join", result.output == {"result": 7})
    add("branch_overlap_observed", host.max_active == 2)
    add("three_total_capability_invocations", result.executed_invocations == 3)
    add("v03_backward_compatible", CapabilityDataflowStaticVerifier().verify(branching_program()).passed)

    mutations = {
        "old_version_rejected": lambda d: d.__setitem__("version", "vdnc-cap-isa/0.3"),
        "single_branch_rejected": lambda d: d["instructions"][3]["args"].__setitem__("branches", d["instructions"][3]["args"]["branches"][:1]),
        "duplicate_name_rejected": lambda d: d["instructions"][3]["args"]["branches"][1].__setitem__("name", "left"),
        "duplicate_destination_rejected": lambda d: d["instructions"][3]["args"]["branches"][1].__setitem__("verified_dst", "%verified_left"),
        "sibling_raw_dependency_rejected": lambda d: d["instructions"][3]["args"]["branches"][1]["request"]["payload"].__setitem__("input", {"$ref": "%raw_left"}),
        "lease_input_rejected": lambda d: d["instructions"][3]["args"]["branches"][0]["request"]["payload"].__setitem__("input", {"$ref": "%left_lease"}),
        "provider_metadata_rejected": lambda d: d["instructions"][3]["args"]["branches"][0].__setitem__("provider_id", "browser"),
        "raw_return_rejected": lambda d: d["instructions"][-1]["args"].__setitem__("src", "%raw_left"),
    }
    for name, mutate in mutations.items():
        data = copy.deepcopy(parallel_program().as_dict()); mutate(data)
        add(name, not CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data)).passed)

    data = copy.deepcopy(parallel_program().as_dict()); data["instructions"][3]["args"]["branches"][1]["name"] = "left"
    invalid = CapabilityDataflowProgram.from_dict(data); _, leases, host = execution_fixture()
    try: CapabilityDataflowVM(host).run(invalid, leases)
    except Exception: pass
    add("static_rejection_has_zero_invocations", host.invocations == 0)

    program, leases, host = execution_fixture(right_output={"wrong": 4}, delays={"left": 0.02})
    try: CapabilityDataflowVM(host).run(program, leases); failure = None
    except CapabilityDataflowExecutionError as exc: failure = exc
    add("verification_failure_blocks_consumer", failure is not None and "consumer" not in host.started)
    add("verification_failure_commits_no_branch", failure is not None and failure.verified_register_digests == {})
    add("failed_group_records_two_invocations", failure is not None and failure.executed_invocations == 2)

    program, leases, host = execution_fixture(raise_stage="right", delays={"left": 0.02})
    try: CapabilityDataflowVM(host).run(program, leases); invoke_failure = None
    except CapabilityDataflowExecutionError as exc: invoke_failure = exc
    add("invoke_failure_waits_for_started_group", invoke_failure is not None and set(host.completed) == {"left", "right"})
    add("invoke_failure_commits_no_branch", invoke_failure is not None and invoke_failure.verified_register_digests == {})

    successful = []
    orders = []
    for delays in ({"left": 0.04, "right": 0.0}, {"left": 0.0, "right": 0.04}):
        p, ls, h = execution_fixture(delays=delays); successful.append(CapabilityDataflowVM(h).run(p, ls)); orders.append(h.completed[:2])
    add("opposite_completion_orders_observed", orders[0] != orders[1])
    add("success_evidence_completion_order_invariant", successful[0].as_dict() == successful[1].as_dict())

    failures = []
    for delays in ({"left": 0.04, "right": 0.0}, {"left": 0.0, "right": 0.04}):
        p, ls, h = execution_fixture(right_output={"wrong": 4}, delays=delays)
        try: CapabilityDataflowVM(h).run(p, ls)
        except CapabilityDataflowExecutionError as exc: failures.append(exc.as_dict())
    add("failure_evidence_completion_order_invariant", len(failures) == 2 and failures[0] == failures[1])
    add("public_failure_provider_blind", not ({"provider", "provider_id", "model", "backend", "opaque_handle"} & set(failures[0])))
    add("canonical_program_digest_stable", all(item.program_digest == parallel_program().digest for item in successful))

    report = {
        "experiment": 54,
        "boundary": "atomic verified parallel branch group with completion-order-independent evidence",
        "total": len(results),
        "passed": sum(row["passed"] for row in results),
        "failed": sum(not row["passed"] for row in results),
        "program_digest": parallel_program().digest,
        "external_ai_api_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in ("experiment", "total", "passed", "failed", "program_digest")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
