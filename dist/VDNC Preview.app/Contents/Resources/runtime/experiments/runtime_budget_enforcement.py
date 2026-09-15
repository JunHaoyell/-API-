from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from experiments.capability_resolver_fixture import signer
from experiments.runtime_budget_fixture import (
    MIB,
    UnavailableRuntimeObserver,
    abstract_task,
    add_budget_candidate,
    add_real_workload_candidate,
    build_budget_registry,
    explicit_task,
    measurement,
    replace_with_modified_budget,
    set_scripted_measurements,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.runtime_budgets import ProcessRuntimeObserver

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/runtime-budget-runtime.json"


def run_case(case_id: str):
    if case_id == "real_rss_violation":
        reg = build_budget_registry()
        add_real_workload_candidate(reg, "impl.real-rss", allocate_mib=32, sleep_ms=40, max_rss_mib=8, max_wall_ms=500, max_cpu_ms=500)
        reg.set_runtime_observer(ProcessRuntimeObserver(sample_interval_seconds=0.001))
        before = reg.artifact_loaders.execution_calls
        try:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.real-rss")); observed="completed"; status=None
        except ExecutionFailed as exc:
            observed="budget_rejected"; status=exc.status
        m = reg.last_runtime_measurements.get("impl.real-rss")
        return {"observed": observed, "status": status, "loader_calls": reg.artifact_loaders.execution_calls-before, "measurement": m.as_dict() if m else None}
    if case_id == "real_wall_violation":
        reg = build_budget_registry()
        add_real_workload_candidate(reg, "impl.real-wall", sleep_ms=70, max_rss_mib=128, max_wall_ms=20, max_cpu_ms=500)
        reg.set_runtime_observer(ProcessRuntimeObserver(sample_interval_seconds=0.001))
        try:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.real-wall")); observed="completed"; status=None
        except ExecutionFailed as exc:
            observed="budget_rejected"; status=exc.status
        m=reg.last_runtime_measurements.get("impl.real-wall")
        return {"observed":observed,"status":status,"measurement":m.as_dict() if m else None}
    if case_id == "real_cpu_violation":
        reg = build_budget_registry()
        add_real_workload_candidate(reg, "impl.real-cpu", cpu_ms=60, max_rss_mib=128, max_wall_ms=500, max_cpu_ms=20)
        reg.set_runtime_observer(ProcessRuntimeObserver(sample_interval_seconds=0.001))
        try:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.real-cpu")); observed="completed"; status=None
        except ExecutionFailed as exc:
            observed="budget_rejected"; status=exc.status
        m=reg.last_runtime_measurements.get("impl.real-cpu")
        return {"observed":observed,"status":status,"measurement":m.as_dict() if m else None}
    if case_id == "real_within_budget":
        reg = build_budget_registry()
        add_real_workload_candidate(reg, "impl.real-fit", allocate_mib=2, sleep_ms=5, cpu_ms=3, max_rss_mib=128, max_wall_ms=500, max_cpu_ms=500)
        reg.set_runtime_observer(ProcessRuntimeObserver(sample_interval_seconds=0.001))
        report=NeuralCapabilityVM(reg).run(explicit_task(reg,"impl.real-fit"))
        m=reg.last_runtime_measurements["impl.real-fit"]
        return {"observed":"completed","selected":report.steps["probe"].selected_capability,"measurement":m.as_dict()}
    if case_id == "measured_fallback":
        reg=build_budget_registry()
        add_budget_candidate(reg,"impl.a.over",installed=True,min_ram_gib=1,max_rss_mib=8)
        add_budget_candidate(reg,"impl.b.safe",installed=True,min_ram_gib=2,max_rss_mib=8)
        set_scripted_measurements(reg,measurement(rss_mib=16),measurement(rss_mib=2))
        report=NeuralCapabilityVM(reg).run(abstract_task())
        return {"observed":"fallback_selected" if report.steps["probe"].selected_capability=="impl.b.safe" else "wrong","selected":report.steps["probe"].selected_capability,"measurements":{k:v.as_dict() for k,v in reg.last_runtime_measurements.items()}}
    if case_id == "missing_budget_filtered":
        reg=build_budget_registry(); add_budget_candidate(reg,"impl.a.missing",installed=True,min_ram_gib=1,attach_budget=False); add_budget_candidate(reg,"impl.b.good",installed=True,min_ram_gib=2); set_scripted_measurements(reg,measurement())
        report=NeuralCapabilityVM(reg).run(abstract_task()); step=report.steps["probe"]
        return {"observed":"good_selected" if step.selected_capability=="impl.b.good" else "wrong","selected":step.selected_capability,"rejections":list(step.resolution_rejections)}
    if case_id == "tampered_budget_filtered":
        reg=build_budget_registry(); add_budget_candidate(reg,"impl.a.tampered",installed=True,min_ram_gib=1); add_budget_candidate(reg,"impl.b.good",installed=True,min_ram_gib=2); replace_with_modified_budget(reg,"impl.a.tampered",max_peak_rss_delta_bytes=128*MIB); set_scripted_measurements(reg,measurement())
        report=NeuralCapabilityVM(reg).run(abstract_task()); step=report.steps["probe"]
        return {"observed":"good_selected" if step.selected_capability=="impl.b.good" else "wrong","selected":step.selected_capability,"rejections":list(step.resolution_rejections)}
    if case_id == "stale_budget_filtered":
        reg=build_budget_registry(); impl,*_=add_budget_candidate(reg,"impl.a.stale",installed=True,min_ram_gib=1,release_epoch=1); add_budget_candidate(reg,"impl.b.good",installed=True,min_ram_gib=2,release_epoch=1)
        s=signer("trusted"); scope=reg.release_scopes["impl.a.stale"]; newer=s.sign_release(release_scope=scope,implementation_id="impl.a.stale",release_epoch=2,capability_manifest_sha256=reg.manifests["impl.a.stale"].digest,implementation_manifest_sha256=impl.digest); reg.require_release_authorization("impl.a.stale",newer,release_scope=scope); resource=replace(reg.resource_profiles["impl.a.stale"],release_epoch=2); reg.require_resource_profile("impl.a.stale",resource,s.sign("resource_profile",resource.digest)); set_scripted_measurements(reg,measurement())
        report=NeuralCapabilityVM(reg).run(abstract_task()); step=report.steps["probe"]
        return {"observed":"good_selected" if step.selected_capability=="impl.b.good" else "wrong","selected":step.selected_capability,"rejections":list(step.resolution_rejections)}
    if case_id == "measurement_unavailable":
        reg=build_budget_registry(); add_budget_candidate(reg,"impl.only",installed=True); reg.set_runtime_observer(UnavailableRuntimeObserver()); before=reg.artifact_loaders.execution_calls
        try:
            NeuralCapabilityVM(reg).run(explicit_task(reg,"impl.only")); observed="completed"; status=None
        except ExecutionFailed as exc:
            observed="measurement_failed_preloader" if exc.status=="runtime_measurement_unavailable" else "wrong"; status=exc.status
        return {"observed":observed,"status":status,"loader_calls":reg.artifact_loaders.execution_calls-before}
    raise ValueError(case_id)


def main() -> None:
    ap=argparse.ArgumentParser(); ap.add_argument("--output",required=True); args=ap.parse_args()
    raw=CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        observed=run_case(case["id"]); rows.append({**case,**observed,"passed":observed["observed"]==case["expected"]})
    real_ids={"real_rss_violation","real_wall_violation","real_cpu_violation","real_within_budget"}
    rejection_ids={"real_rss_violation","real_wall_violation","real_cpu_violation"}
    preloader_ids={"measurement_unavailable"}
    report={
        "experiment":40,
        "corpus_sha256":hashlib.sha256(raw).hexdigest(),
        "total":len(rows),
        "passed":sum(r["passed"] for r in rows),
        "real_measurement_cases":len(real_ids),
        "real_measurement_passed":sum(r["passed"] for r in rows if r["id"] in real_ids),
        "measured_budget_rejections":sum(r["passed"] for r in rows if r["id"] in rejection_ids),
        "automatic_budget_fallbacks":sum(r["passed"] for r in rows if r["id"]=="measured_fallback"),
        "measurement_unavailable_loader_calls":sum(r.get("loader_calls",0) for r in rows if r["id"] in preloader_ids),
        "model_calls":0,
        "results":rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))


if __name__=="__main__": main()
