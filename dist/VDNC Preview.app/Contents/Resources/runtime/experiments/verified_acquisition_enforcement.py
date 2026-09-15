"""Experiment 027 runtime enforcement for verified acquisition and atomic cache commit."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from vdnc_vm.artifacts import ArtifactUnavailableError
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.implementation_manifests import ImplementationManifest
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/verified-acquisition-enforcement.json"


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
        "goal": "runtime verified acquisition boundary",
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
        "implementation_status": route.implementation_status,
        "artifact_digests": list(route.artifact_digests),
    } for route in step.routes]


def _run(case_id: str) -> dict[str, Any]:
    registry = CapabilityRegistry()
    mid_visibility = None

    if case_id == "missing_artifact_transparently_acquired":
        candidate = _register(registry, "candidate", "7")
        descriptor = candidate.artifacts[0]
        good = registry.artifacts.payloads.pop(descriptor.artifact_id)
        registry.register_artifact_source_bytes(descriptor, "source:candidate", good, chunk_size=6)
        program = _program((candidate,), expected_output="7")
    elif case_id == "interrupted_acquisition_blocked":
        candidate = _register(registry, "candidate", "2")
        descriptor = candidate.artifacts[0]
        good = registry.artifacts.payloads.pop(descriptor.artifact_id)
        def interrupted():
            yield good[:7]
            raise ConnectionError("simulated network loss")
        registry.register_artifact_source_stream(descriptor, "source:candidate", interrupted)
        program = _program((candidate,))
    elif case_id == "wrong_content_acquisition_blocked":
        candidate = _register(registry, "candidate", "2")
        descriptor = candidate.artifacts[0]
        registry.artifacts.payloads.pop(descriptor.artifact_id)
        registry.register_artifact_source_bytes(descriptor, "source:candidate", _payload("9"), chunk_size=5)
        program = _program((candidate,))
    elif case_id == "corrupted_cache_repaired_from_bound_source":
        candidate = _register(registry, "candidate", "2")
        descriptor = candidate.artifacts[0]
        good = registry.artifacts.payloads[descriptor.artifact_id]
        registry.register_artifact_source_bytes(descriptor, "source:candidate", good, chunk_size=5)
        registry.artifacts.payloads[descriptor.artifact_id] = _payload("9")
        program = _program((candidate,))
    elif case_id == "failed_primary_acquisition_falls_back":
        primary = _register(registry, "primary", "2")
        alternate = _register(registry, "alternate", "2")
        descriptor = primary.artifacts[0]
        registry.artifacts.payloads.pop(descriptor.artifact_id)
        registry.register_artifact_source_bytes(descriptor, "source:primary", _payload("9"), chunk_size=6)
        program = _program((primary, alternate), primary="primary", fallbacks=("alternate",))
    elif case_id == "valid_committed_cache_skips_network":
        candidate = _register(registry, "candidate", "2")
        descriptor = candidate.artifacts[0]
        registry.register_artifact_source_bytes(
            descriptor, "source:candidate", registry.artifacts.payloads[descriptor.artifact_id]
        )
        program = _program((candidate,))
    elif case_id == "bound_source_removed_before_acquisition":
        candidate = _register(registry, "candidate", "2")
        descriptor = candidate.artifacts[0]
        good = registry.artifacts.payloads.pop(descriptor.artifact_id)
        registry.register_artifact_source_bytes(descriptor, "source:candidate", good)
        registry.artifact_sources.sources.pop("source:candidate")
        program = _program((candidate,))
    elif case_id == "staging_hidden_during_runtime_acquisition":
        candidate = _register(registry, "candidate", "2")
        descriptor = candidate.artifacts[0]
        good = registry.artifacts.payloads.pop(descriptor.artifact_id)
        probe: list[str] = []
        split = len(good) // 2
        def probing_source():
            yield good[:split]
            try:
                registry.artifacts.snapshot(descriptor)
            except ArtifactUnavailableError:
                probe.append("hidden")
            else:
                probe.append("visible")
            yield good[split:]
        registry.register_artifact_source_stream(descriptor, "source:candidate", probing_source)
        program = _program((candidate,))
    else:
        raise ValueError(case_id)

    before_loader = registry.artifact_loaders.execution_calls
    before_acq = registry.artifact_acquirer.acquisition_calls
    before_opens = registry.artifact_sources.open_calls
    before_commits = registry.artifact_acquirer.commits
    before_aborts = registry.artifact_acquirer.aborts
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

    if case_id == "staging_hidden_during_runtime_acquisition":
        mid_visibility = probe[0] if probe else None

    return {
        "outcome": outcome,
        "selected": selected,
        "output": output,
        "loader_calls": registry.artifact_loaders.execution_calls - before_loader,
        "acquisition_calls": registry.artifact_acquirer.acquisition_calls - before_acq,
        "source_opens": registry.artifact_sources.open_calls - before_opens,
        "commits": registry.artifact_acquirer.commits - before_commits,
        "aborts": registry.artifact_acquirer.aborts - before_aborts,
        "mid_transfer_visibility": mid_visibility,
        "staging_entries_after_run": len(registry.artifacts.staging),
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
            and observed["acquisition_calls"] == case["expected_acquisition_calls"]
            and observed["source_opens"] == case["expected_source_opens"]
            and observed["commits"] == case["expected_commits"]
            and observed["aborts"] == case["expected_aborts"]
            and observed["selected"] == case["expected_selected"]
            and observed["output"] == case["expected_output"]
            and observed["staging_entries_after_run"] == 0
            and observed["mid_transfer_visibility"] == case.get("expected_mid_transfer_visibility")
        )
        rows.append({**case, **observed, "passed": passed})

    rejected = [row for row in rows if row["expected_loader_calls"] == 0]
    report = {
        "experiment": 27,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(row["passed"] for row in rows),
        "pre_loader_rejections": len(rejected),
        "loader_calls_in_rejected_cases": sum(row["loader_calls"] for row in rejected),
        "expected_acquisitions": sum(row["expected_acquisition_calls"] for row in rows),
        "actual_acquisitions": sum(row["acquisition_calls"] for row in rows),
        "expected_commits": sum(row["expected_commits"] for row in rows),
        "actual_commits": sum(row["commits"] for row in rows),
        "staging_entries_after_all_cases": sum(row["staging_entries_after_run"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
