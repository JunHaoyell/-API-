from __future__ import annotations

import argparse
import copy
import json
import time
from pathlib import Path

from experiments.deadline_dataflow_fixture import deadline_program, execution_fixture
from experiments.parallel_dataflow_fixture import parallel_program
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    results = []
    def add(name, passed, **details): results.append({"name": name, "passed": bool(passed), **details})

    program, leases, host = execution_fixture(deadline_ms=200, delays={"left": 0.02, "right": 0.02})
    result = CapabilityDataflowVM(host).run(program, leases)
    add("deadline_group_success", result.output == {"result": 7})
    add("successful_branches_overlap", host.max_active == 2)
    add("v04_backward_compatible", CapabilityDataflowStaticVerifier().verify(parallel_program()).passed)

    mutations = {
        "old_version_rejected": lambda d: d.__setitem__("version", "vdnc-cap-isa/0.4"),
        "missing_deadline_rejected": lambda d: d["instructions"][3]["args"].pop("deadline_ms"),
        "zero_deadline_rejected": lambda d: d["instructions"][3]["args"].__setitem__("deadline_ms", 0),
        "boolean_deadline_rejected": lambda d: d["instructions"][3]["args"].__setitem__("deadline_ms", True),
        "oversized_deadline_rejected": lambda d: d["instructions"][3]["args"].__setitem__("deadline_ms", 600_001),
        "duplicate_destination_rejected": lambda d: d["instructions"][3]["args"]["branches"][1].__setitem__("verified_dst", "%verified_left"),
        "sibling_dependency_rejected": lambda d: d["instructions"][3]["args"]["branches"][1]["request"]["payload"].__setitem__("input", {"$ref": "%raw_left"}),
        "provider_metadata_rejected": lambda d: d["instructions"][3]["args"]["branches"][0].__setitem__("provider_id", "browser"),
    }
    for name, mutate in mutations.items():
        data = copy.deepcopy(deadline_program().as_dict()); mutate(data)
        add(name, not CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data)).passed)

    data = deadline_program().as_dict(); data["instructions"][3]["args"]["deadline_ms"] = 0
    invalid = CapabilityDataflowProgram.from_dict(data); _, leases, host = execution_fixture()
    try: CapabilityDataflowVM(host).run(invalid, leases)
    except Exception: pass
    add("static_rejection_zero_invocations", host.invocations == 0)

    program, leases, host = execution_fixture(deadline_ms=20, delays={"right": 0.15})
    started = time.monotonic()
    try: CapabilityDataflowVM(host).run(program, leases); timeout_failure = None
    except CapabilityDataflowExecutionError as exc: timeout_failure = exc
    elapsed = time.monotonic() - started
    before = timeout_failure.as_dict() if timeout_failure else {}
    add("deadline_returns_before_late_branch", timeout_failure is not None and elapsed < 0.10 and "right" not in host.completed)
    add("completed_sibling_not_committed", timeout_failure is not None and timeout_failure.verified_register_digests == {})
    add("timeout_blocks_consumer", "consumer" not in host.started)
    add("timeout_records_all_started_invocations", timeout_failure is not None and timeout_failure.executed_invocations == 2)
    time.sleep(0.17)
    add("late_branch_event_observed", "right" in host.completed)
    add("late_result_cannot_mutate_failure_evidence", timeout_failure is not None and timeout_failure.as_dict() == before)
    add("late_result_cannot_trigger_consumer", "consumer" not in host.started)

    repeat = []
    for _ in range(2):
        p, ls, h = execution_fixture(deadline_ms=10, delays={"right": 0.05})
        try: CapabilityDataflowVM(h).run(p, ls)
        except CapabilityDataflowExecutionError as exc: repeat.append(exc.as_dict())
        time.sleep(0.06)
    add("timeout_evidence_repeatable", len(repeat) == 2 and repeat[0] == repeat[1])

    class StaleFenceAdapter:
        def invoke_many_deadline(self, entries, deadline_ms, fence_token):
            return {"fence_token": "stale", "outputs": {"left": {"value": 3}, "right": {"value": 4}}, "errors": {}, "timed_out": []}
        def invoke(self, lease, request): raise AssertionError("consumer must not execute")
    program, leases, _ = execution_fixture()
    try: CapabilityDataflowVM(StaleFenceAdapter()).run(program, leases); stale = None
    except CapabilityDataflowExecutionError as exc: stale = exc
    add("stale_fence_token_rejected", stale is not None and stale.verified_register_digests == {})

    class ContradictoryAdapter:
        def invoke_many_deadline(self, entries, deadline_ms, fence_token):
            return {"fence_token": fence_token, "outputs": {"left": {"value": 3}, "right": {"value": 4}}, "errors": {}, "timed_out": ["right"]}
        def invoke(self, lease, request): raise AssertionError("consumer must not execute")
    try: CapabilityDataflowVM(ContradictoryAdapter()).run(program, leases); contradictory = None
    except CapabilityDataflowExecutionError as exc: contradictory = exc
    add("output_timeout_contradiction_rejected", contradictory is not None and contradictory.verified_register_digests == {})

    report = {
        "experiment": 55,
        "boundary": "deadline-fenced parallel group with late-result isolation",
        "total": len(results),
        "passed": sum(row["passed"] for row in results),
        "failed": sum(not row["passed"] for row in results),
        "program_digest": deadline_program().digest,
        "external_ai_api_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in ("experiment", "total", "passed", "failed", "program_digest")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
