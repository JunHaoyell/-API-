"""Experiment 025 runtime enforcement for verifier-profile execution authority."""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT, RELATIONS_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram
from vdnc_vm.verifier_profiles import BUILTIN_VERIFIER_PROFILES


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/verifier-profile-enforcement.json"


def _math_program(acceptance: list[dict[str, Any]]) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "runtime verifier boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": "candidate",
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": acceptance,
        }],
    })


def _relation_program(acceptance: list[dict[str, Any]]) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "runtime relation verifier boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": "candidate",
            "capability_contract": RELATIONS_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.relations"].as_dict(),
            "input": {
                "source": "evidence",
                "claims": [{"entity": "A", "relation": "fastest"}],
            },
            "max_attempts": 1,
            "acceptance": acceptance,
        }],
    })


def _trace(step: Any) -> list[dict[str, Any]]:
    return [{
        "capability": route.capability,
        "outcome": route.outcome,
        "action": route.action,
        "manifest_status": route.manifest_status,
        "verifier_status": route.verifier_status,
        "verifier_profile_digest": route.verifier_profile_digest,
    } for route in step.routes]


def _run(case_id: str) -> dict[str, Any]:
    calls = 0
    registry = CapabilityRegistry()

    if case_id in {
        "valid_math_profile", "missing_acceptance_rules",
        "live_profile_removed", "same_id_profile_weakened",
    }:
        def handler(*_: Any) -> str:
            nonlocal calls
            calls += 1
            return "2"
        registry.register("candidate", handler, MATH_CONTRACT, capability_id="tool.math")
        acceptance = [] if case_id == "missing_acceptance_rules" else [
            {"type": "equals", "value": "2"}
        ]
        program = _math_program(acceptance)
        if case_id == "live_profile_removed":
            registry.verifiers.profiles.pop("vdnc.acceptance/v1")
        elif case_id == "same_id_profile_weakened":
            registry.verifiers.profiles["vdnc.acceptance/v1"] = replace(
                BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"], min_rules=0
            )
    elif case_id in {
        "relation_rule_substitution", "relation_unsupported_output",
        "relation_supported_output",
    }:
        unsupported = case_id != "relation_supported_output"

        def handler(*_: Any) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if unsupported:
                return {"status": "unsupported", "checks": [], "reason": "insufficient evidence"}
            return {"status": "supported", "checks": [{"status": "supported"}]}

        registry.register(
            "candidate", handler, RELATIONS_CONTRACT, capability_id="tool.relations"
        )
        acceptance = (
            [{"type": "non_empty"}]
            if case_id == "relation_rule_substitution"
            else [{"type": "relations_valid"}]
        )
        program = _relation_program(acceptance)
    else:
        raise ValueError(case_id)

    before_verify = registry.verifiers.evaluation_calls
    try:
        report = NeuralCapabilityVM(registry).run(program)
        step = report.steps["probe"]
        outcome = "completed"
        selected = step.selected_capability
    except ExecutionFailed as exc:
        step = exc.step_report
        outcome = exc.status
        selected = None

    return {
        "outcome": outcome,
        "selected": selected,
        "handler_calls": calls,
        "verifier_calls": registry.verifiers.evaluation_calls - before_verify,
        "attempts": len(step.attempts),
        "routes": _trace(step),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        observed = _run(case["id"])
        passed = (
            observed["outcome"] == case["expected_outcome"]
            and observed["handler_calls"] == case["expected_handler_calls"]
            and observed["verifier_calls"] == case["expected_verifier_calls"]
        )
        rows.append({**case, **observed, "passed": passed})

    rejected_pre_handler = [
        row for row in rows
        if row["expected_handler_calls"] == 0
    ]
    report = {
        "experiment": 25,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(row["passed"] for row in rows),
        "pre_handler_rejections": len(rejected_pre_handler),
        "handler_calls_in_pre_handler_rejections": sum(
            row["handler_calls"] for row in rejected_pre_handler
        ),
        "expected_profile_evaluations": sum(row["expected_verifier_calls"] for row in rows),
        "actual_profile_evaluations": sum(row["verifier_calls"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
