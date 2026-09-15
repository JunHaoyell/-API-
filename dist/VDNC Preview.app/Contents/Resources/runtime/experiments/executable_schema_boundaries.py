"""Compare descriptor-only contracts with executable invocation boundaries."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from vdnc_vm.capabilities import CapabilityError, CapabilityRegistry
from vdnc_vm.contracts import (
    MATH_CONTRACT,
    RELATIONS_CONTRACT,
    TEXT_MODEL_CONTRACT,
    CapabilityContract,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/executable-schema-boundaries.json"


class DescriptorOnlyRegistry(CapabilityRegistry):
    """The experiment-021 boundary: fingerprint match without value validation."""

    def execute(self, capability, step, context, feedback):
        try:
            handler = self.handlers[capability]
        except KeyError as exc:
            raise CapabilityError(f"capability {capability!r} is not installed") from exc
        expected = step.capability_contract
        if expected is not None:
            actual = self.contracts.get(capability)
            if actual is None or actual.fingerprint != expected.fingerprint:
                raise CapabilityError("contract descriptor is missing or mismatched")
        return handler(step, context, feedback)


UNKNOWN_CONTRACT = CapabilityContract(
    input_schema="experiment.unknown-input/v1",
    output_schema="experiment.unknown-output/v1",
    verifier_profile="vdnc.acceptance/v1",
)


def _case_definition(scenario: str) -> tuple[CapabilityContract, dict[str, Any], Any, list[str], list[dict[str, Any]]]:
    if scenario == "valid_text":
        return TEXT_MODEL_CONTRACT, {}, "ok", [], [{"type": "equals", "value": "ok"}]
    if scenario == "valid_math":
        return MATH_CONTRACT, {"expression": "40 + 2"}, "42", [], [{"type": "equals", "value": "42"}]
    if scenario == "valid_relation":
        output = {"status": "supported", "checks": [{"status": "supported"}]}
        input_value = {"source": "evidence", "claims": [{"entity": "A", "relation": "fastest"}]}
        return RELATIONS_CONTRACT, input_value, output, [], [{"type": "relations_valid"}]
    if scenario == "object_text":
        return TEXT_MODEL_CONTRACT, {}, {"value": "ok"}, [], [{"type": "contains", "value": "ok"}]
    if scenario == "list_text":
        return TEXT_MODEL_CONTRACT, {}, ["ok"], [], [{"type": "contains", "value": "ok"}]
    if scenario == "numeric_math_input":
        return MATH_CONTRACT, {"expression": 42}, "42", [], [{"type": "equals", "value": "42"}]
    if scenario == "extra_math_input":
        return MATH_CONTRACT, {"expression": "40 + 2", "shell": "ignored"}, "42", [], [{"type": "equals", "value": "42"}]
    if scenario == "malformed_decimal":
        return MATH_CONTRACT, {"expression": "40 + 2"}, "forty-two", [], [{"type": "equals", "value": "forty-two"}]
    if scenario == "missing_relation_claims":
        output = {"status": "supported", "checks": [{"status": "supported"}]}
        return RELATIONS_CONTRACT, {"source": "evidence"}, output, [], [{"type": "relations_valid"}]
    if scenario == "malformed_relation_output":
        output = {"status": "supported", "checks": "supported"}
        input_value = {"source": "evidence", "claims": [{"entity": "A", "relation": "fastest"}]}
        return RELATIONS_CONTRACT, input_value, output, [], [{"type": "contains", "value": "supported"}]
    if scenario == "unknown_schema":
        return UNKNOWN_CONTRACT, {}, "ok", [], [{"type": "equals", "value": "ok"}]
    if scenario == "output_fallback":
        return TEXT_MODEL_CONTRACT, {}, {"value": "ok"}, ["compatible"], [{"type": "contains", "value": "ok"}]
    raise ValueError(scenario)


def _run(mode: str, scenario: str) -> dict[str, Any]:
    contract, input_value, primary_output, fallbacks, acceptance = _case_definition(scenario)
    registry = DescriptorOnlyRegistry() if mode == "descriptor-only" else CapabilityRegistry()
    calls = {"primary": 0, "compatible": 0}

    def primary(*_):
        calls["primary"] += 1
        return primary_output

    def compatible(*_):
        calls["compatible"] += 1
        return "ok"

    registry.register("primary", primary, contract)
    if fallbacks:
        registry.register("compatible", compatible, contract)
    task = TaskProgram.from_dict({
        "goal": "executable schema boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": "primary",
            "fallback_capabilities": fallbacks,
            "capability_contract": contract.as_dict(),
            "input": input_value,
            "max_attempts": 1,
            "acceptance": acceptance,
        }],
    })
    try:
        step = NeuralCapabilityVM(registry).run(task).steps["probe"]
        outcome = "completed"
    except ExecutionFailed as exc:
        step = exc.step_report
        outcome = exc.status
    return {
        "actual_outcome": outcome,
        "actual_selected": step.selected_capability,
        "handler_calls": calls,
        "attempt_statuses": [attempt.status for attempt in step.attempts],
        "schema_trace": [{
            "capability": route.capability,
            "input": route.input_schema_status,
            "output": route.output_schema_status,
            "outcome": route.outcome,
            "action": route.action,
        } for route in step.routes],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["descriptor-only", "executable"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        actual = _run(args.mode, case["scenario"])
        passed = (
            actual["actual_outcome"] == case["expected_outcome"]
            and actual["actual_selected"] == case["expected_selected"]
            and actual["handler_calls"] == case["expected_calls"]
        )
        rows.append({**case, **actual, "passed": passed})
    false_accepts = sum(
        row["expected_outcome"] != "completed" and row["actual_outcome"] == "completed"
        for row in rows
    )
    unsafe_selections = sum(
        row["expected_selected"] is not None
        and row["actual_selected"] != row["expected_selected"]
        for row in rows
    )
    report = {
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "false_accepts": false_accepts,
        "unsafe_selections": unsafe_selections,
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in report.items() if key != "results"}))


if __name__ == "__main__":
    main()
