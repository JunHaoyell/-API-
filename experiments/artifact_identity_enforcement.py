"""Experiment 026 runtime enforcement for implementation/artifact identity."""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.implementation_manifests import ImplementationManifest
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/artifact-identity-enforcement.json"


def _payload(output: str) -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _register(registry: CapabilityRegistry, name: str, output: str) -> ImplementationManifest:
    return registry.register_artifact_implementation(
        name,
        artifact_id=f"artifact:{name}",
        payload=_payload(output),
        loader_id="vdnc.json-output/v1",
        contract=MATH_CONTRACT,
        capability_id="tool.math",
    )


def _program(
    implementations: tuple[ImplementationManifest, ...],
    *,
    primary: str = "candidate",
    fallbacks: tuple[str, ...] = (),
    expected_output: str = "2",
) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "runtime artifact identity boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": list(fallbacks),
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "implementation_manifests": [item.as_dict() for item in implementations],
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": expected_output}],
        }],
    })


def _trace(step: Any) -> list[dict[str, Any]]:
    return [{
        "capability": route.capability,
        "outcome": route.outcome,
        "action": route.action,
        "manifest_status": route.manifest_status,
        "verifier_status": route.verifier_status,
        "implementation_status": route.implementation_status,
        "implementation_manifest_digest": route.implementation_manifest_digest,
        "artifact_digests": list(route.artifact_digests),
    } for route in step.routes]


def _run(case_id: str) -> dict[str, Any]:
    registry = CapabilityRegistry()
    expected_output = "2"

    if case_id == "valid_verified_artifact_executes":
        candidate = _register(registry, "candidate", "7")
        program = _program((candidate,), expected_output="7")
    elif case_id == "content_tamper_blocked":
        candidate = _register(registry, "candidate", "2")
        registry.artifacts.payloads[candidate.artifacts[0].artifact_id] = _payload("9")
        program = _program((candidate,))
    elif case_id == "missing_artifact_blocked":
        candidate = _register(registry, "candidate", "2")
        registry.artifacts.payloads.pop(candidate.artifacts[0].artifact_id)
        program = _program((candidate,))
    elif case_id == "implementation_manifest_substitution_blocked":
        candidate = _register(registry, "candidate", "2")
        changed = replace(
            candidate.artifacts[0], media_type="application/octet-stream"
        )
        registry.implementation_manifests["candidate"] = replace(
            candidate, artifacts=(changed,)
        )
        program = _program((candidate,))
    elif case_id == "loader_removed_blocked":
        candidate = _register(registry, "candidate", "2")
        registry.artifact_loaders.loaders.pop("vdnc.json-output/v1")
        program = _program((candidate,))
    elif case_id == "missing_expected_implementation_manifest_blocked":
        _register(registry, "candidate", "2")
        program = _program(())
    elif case_id == "corrupt_primary_falls_back_to_verified_alternate":
        primary = _register(registry, "primary", "2")
        alternate = _register(registry, "alternate", "2")
        registry.artifacts.payloads[primary.artifacts[0].artifact_id] = _payload("9")
        program = _program(
            (primary, alternate),
            primary="primary",
            fallbacks=("alternate",),
        )
    else:
        raise ValueError(case_id)

    before_loader = registry.artifact_loaders.execution_calls
    before_verifier = registry.verifiers.evaluation_calls
    output = None
    try:
        report = NeuralCapabilityVM(registry).run(program)
        step = report.steps["probe"]
        outcome = "completed"
        selected = step.selected_capability
        output = report.final_output
    except ExecutionFailed as exc:
        step = exc.step_report
        outcome = exc.status
        selected = None

    return {
        "outcome": outcome,
        "selected": selected,
        "output": output,
        "loader_calls": registry.artifact_loaders.execution_calls - before_loader,
        "verifier_calls": registry.verifiers.evaluation_calls - before_verifier,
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
            and observed["loader_calls"] == case["expected_loader_calls"]
            and observed["verifier_calls"] == case["expected_verifier_calls"]
            and observed["selected"] == case["expected_selected"]
            and observed["output"] == case["expected_output"]
        )
        rows.append({**case, **observed, "passed": passed})

    pre_loader_rejections = [
        row for row in rows
        if row["expected_loader_calls"] == 0
    ]
    report = {
        "experiment": 26,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(row["passed"] for row in rows),
        "pre_loader_rejections": len(pre_loader_rejections),
        "loader_calls_in_pre_loader_rejections": sum(
            row["loader_calls"] for row in pre_loader_rejections
        ),
        "expected_artifact_loader_executions": sum(row["expected_loader_calls"] for row in rows),
        "actual_artifact_loader_executions": sum(row["loader_calls"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
