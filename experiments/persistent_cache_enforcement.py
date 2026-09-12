from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from vdnc_vm.acquisition import VerifiedArtifactAcquirer
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram

from .persistent_cache_fixture import chunk_plan, descriptor, program_payload
from .persistent_cache_crash_worker import CRASH_EXIT

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "persistent-cache-enforcement.json"


def register_metadata(registry: CapabilityRegistry):
    return registry.register_artifact_implementation(
        "candidate",
        artifact_id="artifact:persistent-candidate",
        payload=program_payload(),
        loader_id="vdnc.json-output/v1",
        contract=MATH_CONTRACT,
        capability_id="tool.math",
    )


def task_for(implementation) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "persistent crash-safe cache enforcement",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": "candidate",
            "fallback_capabilities": [],
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "implementation_manifests": [implementation.as_dict()],
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": "2"}],
        }],
    })


def runtime_registry(root: str):
    registry = CapabilityRegistry()
    implementation = register_metadata(registry)
    store = PersistentArtifactStore(root)
    registry.artifacts = store
    registry.artifact_acquirer = VerifiedArtifactAcquirer(store, registry.artifact_sources)
    return registry, implementation, store


def run_vm(registry: CapabilityRegistry, task: TaskProgram) -> tuple[str, str | None, Any]:
    try:
        report = NeuralCapabilityVM(registry).run(task)
        return "completed", report.steps["probe"].selected_capability, report.final_output
    except ExecutionFailed as exc:
        return exc.status, None, None


def run_crash(root: str, action: str, point: str) -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "experiments.persistent_cache_crash_worker",
         "--root", root, "--action", action, "--crash-point", point],
        cwd=ROOT,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc.returncode


def bind_source(registry: CapabilityRegistry, desc, *, resumable: bool) -> None:
    data = program_payload()
    if resumable:
        registry.register_resumable_artifact_source_bytes(
            desc, chunk_plan(data), "source:candidate", data, transport_chunk_size=7
        )
    else:
        registry.register_artifact_source_bytes(
            desc, "source:candidate", data, chunk_size=7
        )


def scenario(case_id: str) -> dict[str, Any]:
    payload = program_payload(); desc = descriptor(payload); plan = chunk_plan(payload)
    crash_exit: int | None = None

    with tempfile.TemporaryDirectory(prefix="vdnc-exp029-") as root:
        if case_id == "crash_staging_partial_invisible":
            crash_exit = run_crash(root, "staging", "staging:after_append_fsync")
            registry, implementation, store = runtime_registry(root)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "crash_resume_after_two_chunks_resumes":
            crash_exit = run_crash(root, "resume", "resume_chunk:1:after_replace")
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=True)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "crash_resume_temp_before_publish_restarts_zero":
            crash_exit = run_crash(root, "resume", "resume_chunk:0:after_temp_fsync")
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=True)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "crash_before_commit_replace_no_execution":
            crash_exit = run_crash(root, "acquire", "commit:after_temp_fsync")
            registry, implementation, store = runtime_registry(root)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "crash_after_commit_replace_executes_without_network":
            crash_exit = run_crash(root, "acquire", "commit:after_replace")
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=False)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "corrupt_committed_repairs_from_source":
            seed = PersistentArtifactStore(root); seed.install(desc, payload)
            path = seed.committed_path_for(desc); damaged = bytearray(payload); damaged[10] ^= 1; path.write_bytes(bytes(damaged))
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=False)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "torn_resume_binding_restarts_clean":
            seed = PersistentArtifactStore(root); seed.begin_resume(desc, plan.digest)
            binding = seed.resume_path_for(desc, plan.digest) / "binding.json"
            binding.write_text('{"artifact_id":', encoding="utf-8")
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=True)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "orphan_commit_temp_ignored":
            seed = PersistentArtifactStore(root)
            orphan = seed.committed_dir / ".orphan.bin.tmp.deadcafe"
            orphan.write_bytes(payload)
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=False)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        elif case_id == "valid_committed_survives_restart_no_network":
            PersistentArtifactStore(root).install(desc, payload)
            registry, implementation, store = runtime_registry(root)
            bind_source(registry, desc, resumable=False)
            outcome, selected, output = run_vm(registry, task_for(implementation))

        else:
            raise ValueError(case_id)

        try:
            committed = store.snapshot(desc).payload == payload
        except Exception:
            committed = False
        staging_entries = sum(1 for _ in store.staging_dir.iterdir())
        acq = registry.artifact_acquirer
        return {
            "outcome": outcome,
            "selected": selected,
            "output": output,
            "loader_calls": registry.artifact_loaders.execution_calls,
            "crash_exit": crash_exit,
            "source_opens": registry.artifact_sources.open_calls,
            "acquisition_calls": acq.acquisition_calls,
            "reused_chunks": acq.reused_verified_chunks,
            "requested_offsets": list(registry.artifact_sources.requested_offsets),
            "committed": committed,
            "resume_entries": store.resume_entries(),
            "staging_entries": staging_entries,
            "recovery_cleanup_count": store.recovery_cleanup_count,
        }


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    raw = CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        observed = scenario(case["id"])
        passed = (
            observed["outcome"] == case["expected_outcome"]
            and observed["selected"] == case["expected_selected"]
            and observed["output"] == case["expected_output"]
            and observed["loader_calls"] == case["expected_loader_calls"]
            and observed["crash_exit"] == case["expected_crash_exit"]
            and observed["source_opens"] == case["expected_source_opens"]
            and observed["acquisition_calls"] == case["expected_acquisition_calls"]
            and observed["reused_chunks"] == case["expected_reused_chunks"]
            and observed["requested_offsets"] == case["expected_offsets"]
            and observed["committed"] == case["expected_committed"]
            and observed["resume_entries"] == case["expected_resume_entries"]
            and observed["staging_entries"] == case["expected_staging_entries"]
        )
        rows.append({**case, **observed, "passed": passed})
    nonexec=[r for r in rows if r["expected_loader_calls"]==0]
    crash_cases=[r for r in rows if r["expected_crash_exit"] is not None]
    report={
        "experiment":29,
        "corpus_sha256":hashlib.sha256(raw).hexdigest(),
        "total":len(rows),
        "passed":sum(r["passed"] for r in rows),
        "abrupt_crash_cases":len(crash_cases),
        "expected_crash_exits":len(crash_cases),
        "actual_crash_exits":sum(r["crash_exit"]==CRASH_EXIT for r in crash_cases),
        "pre_loader_nonexecution_cases":len(nonexec),
        "loader_calls_in_nonexecution_cases":sum(r["loader_calls"] for r in nonexec),
        "expected_resume_reuse_chunks":sum(r["expected_reused_chunks"] for r in rows),
        "actual_resume_reuse_chunks":sum(r["reused_chunks"] for r in rows),
        "staging_entries_after_cases":sum(r["staging_entries"] for r in rows),
        "resume_entries_after_cases":sum(r["resume_entries"] for r in rows),
        "model_calls":0,
        "results":rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__ == "__main__": main()
