from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.capability_resolver_fixture import CAPABILITY_ID, abstract_task, add_candidate, build_registry, wrong_contract
from vdnc_vm.release_freshness import ReleaseFloor
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT=Path(__file__).resolve().parents[1]
CORPUS=ROOT/"benchmarks/capability-resolver-enforcement.json"


def run_case(case_id: str) -> dict:
    reg=build_registry(); vm=NeuralCapabilityVM(reg)
    if case_id=="abstract_cached_executes":
        add_candidate(reg,"impl.cached",installed=True); before=reg.artifact_loaders.execution_calls; report=vm.run(abstract_task()); step=report.steps["probe"]
        return {"observed":"completed","selected":step.selected_capability,"loader_calls":reg.artifact_loaders.execution_calls-before,"declared_impls":len(abstract_task().steps[0].implementation_manifests)}
    if case_id=="cached_preferred_over_download":
        add_candidate(reg,"impl.a.download",source=True); add_candidate(reg,"impl.z.cached",installed=True); report=vm.run(abstract_task()); return {"observed":"cached_selected" if report.steps["probe"].selected_capability=="impl.z.cached" else "wrong","selected":report.steps["probe"].selected_capability}
    if case_id=="untrusted_filtered_preloader":
        add_candidate(reg,"impl.a.untrusted",installed=True,trusted=False); add_candidate(reg,"impl.b.good",installed=True); before=reg.artifact_loaders.execution_calls; report=vm.run(abstract_task()); return {"observed":"trusted_selected" if report.steps["probe"].selected_capability=="impl.b.good" else "wrong","loader_calls":reg.artifact_loaders.execution_calls-before,"rejections":list(report.steps["probe"].resolution_rejections)}
    if case_id=="wrong_manifest_filtered":
        add_candidate(reg,"impl.a.wrong",installed=True,contract=wrong_contract()); add_candidate(reg,"impl.b.good",installed=True); report=vm.run(abstract_task()); return {"observed":"trusted_selected" if report.steps["probe"].selected_capability=="impl.b.good" else "wrong","rejections":list(report.steps["probe"].resolution_rejections)}
    if case_id=="rollback_filtered":
        impl,_,_,release=add_candidate(reg,"impl.a.old",installed=True,release_epoch=1); add_candidate(reg,"impl.b.good",installed=True); reg.release_freshness.floors[(release.publisher_id,release.release_scope)]=ReleaseFloor(release.publisher_id,release.release_scope,impl.implementation_id,2,impl.digest); report=vm.run(abstract_task()); return {"observed":"trusted_selected" if report.steps["probe"].selected_capability=="impl.b.good" else "wrong","rejections":list(report.steps["probe"].resolution_rejections)}
    if case_id=="bad_primary_auto_fallback":
        add_candidate(reg,"impl.a.bad",source=True,bad_source=True); add_candidate(reg,"impl.b.good",source=True); report=vm.run(abstract_task()); step=report.steps["probe"]; return {"observed":"fallback_completed" if step.selected_capability=="impl.b.good" else "wrong","selected":step.selected_capability,"fallback_routes":sum(r.action=="fallback" for r in step.routes)}
    if case_id=="no_eligible_stops_preloader":
        add_candidate(reg,"impl.untrusted",installed=True,trusted=False); before=reg.artifact_loaders.execution_calls
        try: vm.run(abstract_task()); observed="completed"; status=None
        except ExecutionFailed as exc: observed="failed"; status=exc.status
        return {"observed":observed,"status":status,"loader_calls":reg.artifact_loaders.execution_calls-before}
    if case_id=="deterministic_equal_rank_order":
        add_candidate(reg,"impl.b",installed=True); add_candidate(reg,"impl.a",installed=True); expected=abstract_task().steps[0].capability_manifest; resolved=reg.resolve_capability(CAPABILITY_ID,expected); return {"observed":resolved.implementation_ids[0],"order":list(resolved.implementation_ids)}
    if case_id=="missing_artifact_filtered":
        add_candidate(reg,"impl.a.missing"); add_candidate(reg,"impl.b.good",installed=True); report=vm.run(abstract_task()); return {"observed":"trusted_selected" if report.steps["probe"].selected_capability=="impl.b.good" else "wrong","rejections":list(report.steps["probe"].resolution_rejections)}
    raise ValueError(case_id)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--output",required=True); args=ap.parse_args(); raw=CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        obs=run_case(case["id"]); rows.append({**case,**obs,"passed":obs["observed"]==case["expected"]})
    report={"experiment":38,"corpus_sha256":hashlib.sha256(raw).hexdigest(),"total":len(rows),"passed":sum(r["passed"] for r in rows),"model_independent_tasks":sum(r["id"]=="abstract_cached_executes" and r.get("declared_impls")==0 for r in rows),"trusted_filter_cases":4,"trusted_filter_passed":sum(r["passed"] for r in rows if r["id"] in {"untrusted_filtered_preloader","wrong_manifest_filtered","rollback_filtered","missing_artifact_filtered"}),"fallback_cases":1,"fallback_successes":sum(r["id"]=="bad_primary_auto_fallback" and r["passed"] for r in rows),"pre_loader_failure_cases":1,"loader_calls_in_pre_loader_failures":sum(r.get("loader_calls",0) for r in rows if r["id"]=="no_eligible_stops_preloader"),"model_calls":0,"results":rows}
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n"); print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__=="__main__": main()
