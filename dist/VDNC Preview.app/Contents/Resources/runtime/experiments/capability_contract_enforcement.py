"""Exercise contract enforcement at the capability invocation boundary."""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.capabilities import CapabilityError, CapabilityRegistry
from vdnc_vm.contracts import LITERAL_CONTRACT, TEXT_MODEL_CONTRACT
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


CORPUS = Path("benchmarks/capability-contract-enforcement.json")


def _program(primary, fallbacks):
    return TaskProgram.from_dict({
        "goal": "contract enforcement",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": fallbacks,
            "capability_contract": TEXT_MODEL_CONTRACT.as_dict(),
            "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": "ok"}],
        }],
    })


def _run(scenario):
    registry = CapabilityRegistry()
    calls = {"primary": 0, "wrong": 0, "opaque": 0, "compatible": 0}

    def succeeds(name):
        def handler(step, context, feedback):
            calls[name] += 1
            return "ok"
        return handler

    def unavailable(step, context, feedback):
        calls["primary"] += 1
        raise CapabilityError("unavailable")

    if scenario == "matching_primary":
        registry.register("primary", succeeds("primary"), TEXT_MODEL_CONTRACT)
        program = _program("primary", [])
    elif scenario == "missing_primary":
        registry.register("compatible", succeeds("compatible"), TEXT_MODEL_CONTRACT)
        program = _program("missing", ["compatible"])
    elif scenario == "mismatched_primary":
        registry.register("wrong", succeeds("wrong"), LITERAL_CONTRACT)
        program = _program("wrong", [])
    elif scenario == "missing_descriptor":
        registry.register("opaque", succeeds("opaque"))
        program = _program("opaque", [])
    elif scenario == "skip_mismatch":
        registry.register("primary", unavailable, TEXT_MODEL_CONTRACT)
        registry.register("wrong", succeeds("wrong"), LITERAL_CONTRACT)
        registry.register("compatible", succeeds("compatible"), TEXT_MODEL_CONTRACT)
        program = _program("primary", ["wrong", "compatible"])
    else:
        raise ValueError(scenario)

    try:
        report = NeuralCapabilityVM(registry).run(program)
        step = report.steps["probe"]
        outcome = "completed"
    except ExecutionFailed as exc:
        step = exc.step_report
        outcome = exc.status
    routes = [{
        "capability": route.capability,
        "contract_status": route.contract_status,
        "contract_fingerprint": route.contract_fingerprint,
        "outcome": route.outcome,
        "action": route.action,
        "next_capability": route.next_capability,
    } for route in step.routes]
    return {
        "actual_outcome": outcome,
        "actual_selected": step.selected_capability,
        "actual_contract_statuses": [route["contract_status"] for route in routes],
        "handler_calls": calls,
        "attempts": len(step.attempts),
        "routes": routes,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        actual = _run(case["scenario"])
        passed = (
            actual["actual_outcome"] == case["expected_outcome"]
            and actual["actual_selected"] == case["expected_selected"]
            and actual["actual_contract_statuses"] == case["expected_contract_statuses"]
        )
        rows.append({**case, **actual, "passed": passed})
    report = {
        "mode": "runtime-fingerprint-enforcement",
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
