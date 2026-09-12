"""Experiment 024: runtime enforcement of content-bound capability manifests."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram
from vdnc_vm.schema_validation import ExecutableSchemaRegistry, build_default_schema_registry


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/capability-manifest-enforcement.json"


def _program(primary: str, fallbacks: list[str] | None = None) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "manifest enforcement",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": fallbacks or [],
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": "2"}],
        }],
    })


def _mutated_input_registry() -> ExecutableSchemaRegistry:
    documents = build_default_schema_registry().schemas
    documents["vdnc.math-expression/v1"]["properties"]["input"]["properties"]["expression"].pop("minLength")
    registry = ExecutableSchemaRegistry()
    for schema_id, document in documents.items():
        registry.register(schema_id, document)
    return registry


def _trace(report: Any) -> list[dict[str, Any]]:
    return [
        {
            "capability": route.capability,
            "contract_status": route.contract_status,
            "manifest_status": route.manifest_status,
            "manifest_digest": route.manifest_digest,
            "action": route.action,
            "outcome": route.outcome,
        }
        for route in report.routes
    ]


def _run(case_id: str) -> dict[str, Any]:
    calls: dict[str, int] = {}

    def handler(name: str):
        def execute(*_args: Any) -> str:
            calls[name] = calls.get(name, 0) + 1
            return "2"
        return execute

    if case_id == "matching_alternate_implementation":
        registry = CapabilityRegistry()
        registry.register("math.fast", handler("math.fast"), MATH_CONTRACT, capability_id="tool.math")
        report = NeuralCapabilityVM(registry).run(_program("math.fast"))
        return {
            "outcome": "completed",
            "calls": calls,
            "selected": report.steps["probe"].selected_capability,
            "routes": _trace(report.steps["probe"]),
        }

    if case_id == "same_id_input_schema_substitution":
        registry = CapabilityRegistry(schemas=_mutated_input_registry())
        registry.register("candidate", handler("candidate"), MATH_CONTRACT, capability_id="tool.math")
        program = _program("candidate")
    elif case_id == "wrong_capability_identity":
        registry = CapabilityRegistry()
        registry.register("candidate", handler("candidate"), MATH_CONTRACT, capability_id="tool.not-math")
        program = _program("candidate")
    elif case_id == "missing_manifest":
        registry = CapabilityRegistry()
        registry.register("candidate", handler("candidate"), MATH_CONTRACT, capability_id="tool.math")
        registry.manifests.pop("candidate")
        program = _program("candidate")
    elif case_id == "live_schema_drift":
        registry = CapabilityRegistry()
        registry.register("candidate", handler("candidate"), MATH_CONTRACT, capability_id="tool.math")
        registry.schemas._schemas["vdnc.math-expression/v1"]["properties"]["input"]["properties"]["expression"].pop("minLength")
        program = _program("candidate")
    elif case_id == "fallback_skips_wrong_manifest":
        registry = CapabilityRegistry()
        registry.register("wrong", handler("wrong"), MATH_CONTRACT, capability_id="tool.not-math")
        registry.register("right", handler("right"), MATH_CONTRACT, capability_id="tool.math")
        report = NeuralCapabilityVM(registry).run(_program("missing", ["wrong", "right"]))
        return {
            "outcome": "completed",
            "calls": calls,
            "selected": report.steps["probe"].selected_capability,
            "routes": _trace(report.steps["probe"]),
        }
    else:
        raise ValueError(case_id)

    try:
        NeuralCapabilityVM(registry).run(program)
    except ExecutionFailed as exc:
        step = exc.step_report
        return {
            "outcome": exc.status,
            "calls": calls,
            "selected": None,
            "routes": _trace(step) if step is not None else [],
        }
    return {"outcome": "completed", "calls": calls, "selected": None, "routes": []}


def _case_passed(case: dict[str, Any], observed: dict[str, Any]) -> bool:
    case_id = case["id"]
    if observed["outcome"] != case["expected_outcome"]:
        return False
    if case_id == "matching_alternate_implementation":
        return observed["calls"] == {"math.fast": 1} and observed["selected"] == "math.fast" and observed["routes"][-1]["manifest_status"] == "verified"
    if case_id == "same_id_input_schema_substitution":
        return observed["calls"] == {} and observed["routes"][0]["manifest_status"] == "mismatch"
    if case_id == "wrong_capability_identity":
        return observed["calls"] == {} and observed["routes"][0]["manifest_status"] == "mismatch"
    if case_id == "missing_manifest":
        return observed["calls"] == {} and observed["routes"][0]["manifest_status"] == "manifest_missing"
    if case_id == "live_schema_drift":
        return observed["calls"] == {} and observed["routes"][0]["manifest_status"] == "schema_binding_mismatch"
    if case_id == "fallback_skips_wrong_manifest":
        return (
            observed["calls"] == {"right": 1}
            and observed["selected"] == "right"
            and [item["manifest_status"] for item in observed["routes"]]
            == ["unavailable", "mismatch", "verified"]
        )
    return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    cases = json.loads(raw)
    results = []
    for case in cases:
        observed = _run(case["id"])
        results.append({**case, **observed, "passed": _case_passed(case, observed)})

    report = {
        "experiment": 24,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(results),
        "passed": sum(item["passed"] for item in results),
        "handler_calls_in_rejected_cases": sum(
            sum(item["calls"].values())
            for item in results
            if item["expected_outcome"] != "completed"
        ),
        "model_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
