from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from vdnc_vm.acquisition import ArtifactChunkPlan, VerifiedArtifactAcquirer
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "resumable-chunk-enforcement.json"


def payload(output: str) -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def register(registry: CapabilityRegistry, name: str, output: str = "2"):
    return registry.register_artifact_implementation(
        name,
        artifact_id=f"artifact:{name}",
        payload=payload(output),
        loader_id="vdnc.json-output/v1",
        contract=MATH_CONTRACT,
        capability_id="tool.math",
    )


def program(*implementations, primary="candidate", fallbacks=(), expected="2"):
    return TaskProgram.from_dict({
        "goal": "resumable chunk enforcement",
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
            "acceptance": [{"type": "equals", "value": expected}],
        }],
    })


def run_vm(registry: CapabilityRegistry, task: TaskProgram) -> tuple[str, str | None, Any, Any]:
    try:
        report = NeuralCapabilityVM(registry).run(task)
        return "completed", report.steps["probe"].selected_capability, report.final_output, report.steps["probe"]
    except ExecutionFailed as exc:
        return exc.status, None, None, exc.step_report


def seed_verified_chunks(registry: CapabilityRegistry, descriptor, plan, count: int) -> None:
    good = payload("2")
    key = registry.artifacts.begin_resume(descriptor, plan.digest)
    for index in range(count):
        start = index * plan.chunk_size
        end = start + plan.expected_chunk_size(index)
        chunk = good[start:end]
        plan.verify_chunk(index, chunk)
        registry.artifacts.append_resume_chunk(key, chunk)


def scenario(case_id: str) -> dict[str, Any]:
    registry = CapabilityRegistry()
    candidate = register(registry, "candidate", "2")
    descriptor = candidate.artifacts[0]
    good = registry.artifacts.payloads[descriptor.artifact_id]
    plan = ArtifactChunkPlan.from_bytes(descriptor, good, chunk_size=8)
    registry.artifacts.payloads.pop(descriptor.artifact_id)
    task = program(candidate)
    first_outcome = None

    if case_id in {"first_interruption_keeps_verified_checkpoint", "second_run_resumes_and_executes", "acquirer_restart_resumes_checkpoint"}:
        calls = 0
        def ranged(offset):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield good[:17]
                raise ConnectionError("simulated disconnect")
            yield good[offset:]
        registry.register_resumable_artifact_source_range(descriptor, plan, "source:candidate", ranged)
        if case_id == "first_interruption_keeps_verified_checkpoint":
            outcome, selected, output, step = run_vm(registry, task)
        else:
            first_outcome, _, _, _ = run_vm(registry, task)
            if case_id == "acquirer_restart_resumes_checkpoint":
                # Simulate a new runtime process/acquirer object while preserving
                # the durable store checkpoint and source registry.
                registry.artifact_acquirer = VerifiedArtifactAcquirer(
                    registry.artifacts, registry.artifact_sources
                )
                registry.artifact_acquirer.bind_resumable(descriptor, "source:candidate", plan)
            outcome, selected, output, step = run_vm(registry, task)

    elif case_id == "source_changes_between_attempts_blocked":
        bad_bytes = bytearray(good); bad_bytes[24] ^= 1; bad = bytes(bad_bytes); calls = 0
        def ranged(offset):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield good[:17]
                raise ConnectionError("simulated disconnect")
            yield bad[offset:]
        registry.register_resumable_artifact_source_range(descriptor, plan, "source:candidate", ranged)
        first_outcome, _, _, _ = run_vm(registry, task)
        outcome, selected, output, step = run_vm(registry, task)

    elif case_id == "corrupted_checkpoint_restarts_from_zero":
        seed_verified_chunks(registry, descriptor, plan, 1)
        key = next(iter(registry.artifacts.resume_chunks))
        registry.artifacts.resume_chunks[key][0] = b"!" + registry.artifacts.resume_chunks[key][0][1:]
        registry.register_resumable_artifact_source_bytes(
            descriptor, plan, "source:candidate", good, transport_chunk_size=7
        )
        outcome, selected, output, step = run_vm(registry, task)

    elif case_id == "server_ignores_range_blocked":
        seed_verified_chunks(registry, descriptor, plan, 1)
        def ignores_range(offset):
            yield good
        registry.register_resumable_artifact_source_range(
            descriptor, plan, "source:candidate", ignores_range
        )
        outcome, selected, output, step = run_vm(registry, task)

    elif case_id == "failed_resumed_primary_falls_back":
        alternate = register(registry, "alternate", "2")
        seed_verified_chunks(registry, descriptor, plan, 2)
        bad_bytes = bytearray(good); bad_bytes[24] ^= 1; bad = bytes(bad_bytes)
        def changed(offset):
            yield bad[offset:]
        registry.register_resumable_artifact_source_range(
            descriptor, plan, "source:primary", changed
        )
        task = program(candidate, alternate, primary="candidate", fallbacks=("alternate",))
        outcome, selected, output, step = run_vm(registry, task)

    elif case_id == "valid_cache_skips_resumable_source":
        registry.artifacts.install(descriptor, good)
        registry.register_resumable_artifact_source_bytes(
            descriptor, plan, "source:candidate", good, transport_chunk_size=5
        )
        outcome, selected, output, step = run_vm(registry, task)

    elif case_id == "clean_first_resumable_acquisition":
        registry.register_resumable_artifact_source_bytes(
            descriptor, plan, "source:candidate", good, transport_chunk_size=5
        )
        outcome, selected, output, step = run_vm(registry, task)

    else:
        raise ValueError(case_id)

    acq = registry.artifact_acquirer
    return {
        "outcome": outcome,
        "first_outcome": first_outcome,
        "selected": selected,
        "output": output,
        "loader_calls": registry.artifact_loaders.execution_calls,
        "acquisition_calls": acq.acquisition_calls,
        "source_opens": registry.artifact_sources.open_calls,
        "commits": acq.commits,
        "resume_entries": registry.artifacts.resume_entries(),
        "reused_chunks": acq.reused_verified_chunks,
        "resume_resets": acq.resume_resets,
        "requested_offsets": list(registry.artifact_sources.requested_offsets),
    }


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    raw = CORPUS.read_bytes(); rows = []
    for case in json.loads(raw):
        observed = scenario(case["id"])
        passed = (
            observed["outcome"] == case["expected_outcome"]
            and observed["first_outcome"] == case.get("expected_first_outcome")
            and observed["selected"] == case["expected_selected"]
            and observed["output"] == case["expected_output"]
            and observed["loader_calls"] == case["expected_loader_calls"]
            and observed["acquisition_calls"] == case["expected_acquisition_calls"]
            and observed["source_opens"] == case["expected_source_opens"]
            and observed["commits"] == case["expected_commits"]
            and observed["resume_entries"] == case["expected_resume_entries"]
            and observed["reused_chunks"] == case["expected_reused_chunks"]
            and observed["resume_resets"] == case["expected_resume_resets"]
            and observed["requested_offsets"] == case["expected_offsets"]
        )
        rows.append({**case, **observed, "passed": passed})
    failures = [r for r in rows if r["expected_loader_calls"] == 0]
    report = {
        "experiment": 28,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "pre_loader_nonexecution_cases": len(failures),
        "loader_calls_in_nonexecution_cases": sum(r["loader_calls"] for r in failures),
        "expected_resume_reuse_chunks": sum(r["expected_reused_chunks"] for r in rows),
        "actual_resume_reuse_chunks": sum(r["reused_chunks"] for r in rows),
        "expected_resume_resets": sum(r["expected_resume_resets"] for r in rows),
        "actual_resume_resets": sum(r["resume_resets"] for r in rows),
        "resume_entries_after_cases": sum(r["resume_entries"] for r in rows if r["id"] != "first_interruption_keeps_verified_checkpoint"),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
