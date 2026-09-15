from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.device_resource_fixture import (
    GIB,
    abstract_task,
    add_resource_candidate,
    build_resource_registry,
    device,
    explicit_task,
    replace_with_modified_profile,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/device-resource-enforcement.json"


def run_case(case_id: str) -> dict:
    if case_id == "ram_downgrade":
        reg = build_resource_registry(profile=device(ram_gib=4))
        add_resource_candidate(reg, "impl.a.large", installed=True, min_ram_gib=8)
        add_resource_candidate(reg, "impl.b.small", source=True, min_ram_gib=2)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "small_selected" if step.selected_capability == "impl.b.small" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "gpu_to_cpu":
        reg = build_resource_registry(profile=device(accelerators=("cpu",)))
        add_resource_candidate(reg, "impl.a.gpu", installed=True, required_accelerators=("cpu", "cuda"))
        add_resource_candidate(reg, "impl.b.cpu", installed=True)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "cpu_selected" if step.selected_capability == "impl.b.cpu" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "architecture_fallback":
        reg = build_resource_registry(profile=device(architecture="x86_64"))
        add_resource_candidate(reg, "impl.a.arm", installed=True, supported_architectures=("arm64",))
        add_resource_candidate(reg, "impl.b.portable", installed=True)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "portable_selected" if step.selected_capability == "impl.b.portable" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "cpu_fallback":
        reg = build_resource_registry(profile=device(cpu_threads=4))
        add_resource_candidate(reg, "impl.a.heavy", installed=True, min_cpu_threads=8)
        add_resource_candidate(reg, "impl.b.light", installed=True, min_cpu_threads=2)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "light_selected" if step.selected_capability == "impl.b.light" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "disk_fallback":
        reg = build_resource_registry(profile=device(disk_gib=2))
        add_resource_candidate(reg, "impl.a.large", installed=True, min_disk_gib=4)
        add_resource_candidate(reg, "impl.b.small", installed=True, min_disk_gib=1)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "small_selected" if step.selected_capability == "impl.b.small" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "missing_profile_filtered":
        reg = build_resource_registry()
        add_resource_candidate(reg, "impl.a.missing", installed=True, attach_profile=False)
        add_resource_candidate(reg, "impl.b.good", installed=True)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "good_selected" if step.selected_capability == "impl.b.good" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "tampered_profile_filtered":
        reg = build_resource_registry(profile=device(ram_gib=2))
        add_resource_candidate(reg, "impl.a.tampered", installed=True, min_ram_gib=8)
        add_resource_candidate(reg, "impl.b.good", installed=True, min_ram_gib=1)
        replace_with_modified_profile(reg, "impl.a.tampered", min_ram_bytes=1 * GIB)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "good_selected" if step.selected_capability == "impl.b.good" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "stale_resource_profile_filtered":
        reg = build_resource_registry()
        impl, *_ = add_resource_candidate(reg, "impl.a.stale", installed=True, release_epoch=1)
        add_resource_candidate(reg, "impl.b.good", installed=True, release_epoch=1)
        from experiments.capability_resolver_fixture import signer
        sig = signer("trusted")
        scope = reg.release_scopes["impl.a.stale"]
        newer = sig.sign_release(
            release_scope=scope, implementation_id="impl.a.stale", release_epoch=2,
            capability_manifest_sha256=reg.manifests["impl.a.stale"].digest,
            implementation_manifest_sha256=impl.digest,
        )
        reg.require_release_authorization("impl.a.stale", newer, release_scope=scope)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "good_selected" if step.selected_capability == "impl.b.good" else "wrong", "selected": step.selected_capability, "rejections": list(step.resolution_rejections)}
    if case_id == "lower_resource_equal_state":
        reg = build_resource_registry(profile=device(ram_gib=16, cpu_threads=16))
        add_resource_candidate(reg, "impl.a.heavy", installed=True, min_ram_gib=8, min_cpu_threads=8)
        add_resource_candidate(reg, "impl.z.light", installed=True, min_ram_gib=2, min_cpu_threads=2)
        step = NeuralCapabilityVM(reg).run(abstract_task()).steps["probe"]
        return {"observed": "light_selected" if step.selected_capability == "impl.z.light" else "wrong", "selected": step.selected_capability}
    if case_id == "runtime_resource_recheck":
        reg = build_resource_registry(profile=device(ram_gib=8))
        state = {"ram": 8}
        reg.set_device_profile_provider(lambda: device(ram_gib=state["ram"]))
        add_resource_candidate(reg, "impl.concrete", installed=True, min_ram_gib=4)
        resolved = reg.resolve_capability("neural.transformer.text-probe", reg.manifests["impl.concrete"])
        state["ram"] = 2
        before = reg.artifact_loaders.execution_calls
        try:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.concrete"))
            observed, status = "completed", None
        except ExecutionFailed as exc:
            observed, status = "failed_preloader", exc.status
        return {"observed": observed, "status": status, "resolved_before_change": list(resolved.implementation_ids), "loader_calls": reg.artifact_loaders.execution_calls - before}
    if case_id == "no_eligible_candidate":
        reg = build_resource_registry(profile=device(ram_gib=1, disk_gib=1, cpu_threads=1))
        add_resource_candidate(reg, "impl.too-large", installed=True, min_ram_gib=4)
        before = reg.artifact_loaders.execution_calls
        try:
            NeuralCapabilityVM(reg).run(abstract_task())
            observed, status = "completed", None
        except ExecutionFailed as exc:
            observed, status = "failed_preloader", exc.status
        return {"observed": observed, "status": status, "loader_calls": reg.artifact_loaders.execution_calls - before}
    raise ValueError(case_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        observed = run_case(case["id"])
        rows.append({**case, **observed, "passed": observed["observed"] == case["expected"]})
    resource_filter_ids = {
        "ram_downgrade", "gpu_to_cpu", "architecture_fallback", "cpu_fallback",
        "disk_fallback", "missing_profile_filtered", "tampered_profile_filtered",
        "stale_resource_profile_filtered",
    }
    downgrade_ids = {"ram_downgrade", "gpu_to_cpu", "architecture_fallback", "cpu_fallback", "disk_fallback"}
    preloader_ids = {"runtime_resource_recheck", "no_eligible_candidate"}
    report = {
        "experiment": 39,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(row["passed"] for row in rows),
        "resource_filter_cases": len(resource_filter_ids),
        "resource_filter_passed": sum(row["passed"] for row in rows if row["id"] in resource_filter_ids),
        "automatic_downgrade_cases": len(downgrade_ids),
        "automatic_downgrade_successes": sum(row["passed"] for row in rows if row["id"] in downgrade_ids),
        "resource_cost_ranking_cases": 1,
        "resource_cost_ranking_passed": sum(row["passed"] for row in rows if row["id"] == "lower_resource_equal_state"),
        "pre_loader_nonexecution_cases": len(preloader_ids),
        "loader_calls_in_pre_loader_nonexecution_cases": sum(row.get("loader_calls", 0) for row in rows if row["id"] in preloader_ids),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
