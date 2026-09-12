from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from experiments.publisher_identity_fixture import (
    attach,
    build_registry,
    chain_for,
    forged,
    register_candidate,
    task,
    trust_for,
)
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/publisher-identity-enforcement.json"


def _failed_run(reg, impl) -> tuple[str, int, str | None]:
    before = reg.artifact_loaders.execution_calls
    try:
        NeuralCapabilityVM(reg).run(task(impl))
        return "completed", reg.artifact_loaders.execution_calls - before, None
    except ExecutionFailed as exc:
        return "failed", reg.artifact_loaders.execution_calls - before, exc.status


def run_case(case_id: str) -> dict:
    if case_id == "valid_same_publisher_executes":
        reg, impl = build_registry(); attach(reg, impl, chain_for(reg, impl), trust_for("alpha-old"))
        before = reg.artifact_loaders.execution_calls
        out = NeuralCapabilityVM(reg).run(task(impl)).final_output
        return {"observed":"completed","loader_calls":reg.artifact_loaders.execution_calls-before,"output":out,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "missing_chain_stops_preloader":
        reg, impl = build_registry(); reg.publisher_enforced_implementations.add("candidate")
        observed, calls, status = _failed_run(reg, impl)
        return {"observed":observed,"loader_calls":calls,"status":status,"verified_chains":0}

    if case_id == "untrusted_key_stops_preloader":
        reg, impl = build_registry(); attach(reg, impl, chain_for(reg, impl), trust_for())
        observed, calls, status = _failed_run(reg, impl)
        return {"observed":observed,"loader_calls":calls,"status":status,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "forged_signature_stops_preloader":
        reg, impl = build_registry(); chain=chain_for(reg, impl); chain=replace(chain, implementation=forged(chain.implementation)); attach(reg, impl, chain, trust_for("alpha-old"))
        observed, calls, status = _failed_run(reg, impl)
        return {"observed":observed,"loader_calls":calls,"status":status,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "type_confusion_stops_preloader":
        reg, impl = build_registry(); attach(reg, impl, chain_for(reg, impl, capability_type="implementation_manifest"), trust_for("alpha-old"))
        observed, calls, status = _failed_run(reg, impl)
        return {"observed":observed,"loader_calls":calls,"status":status,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "cross_publisher_stops_preloader":
        reg, impl = build_registry(); attach(reg, impl, chain_for(reg, impl, capability_signer="alpha-old", implementation_signer="beta"), trust_for("alpha-old","beta"))
        observed, calls, status = _failed_run(reg, impl)
        return {"observed":observed,"loader_calls":calls,"status":status,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "rotated_key_executes":
        reg, impl = build_registry(); attach(reg, impl, chain_for(reg, impl, capability_signer="alpha-old", implementation_signer="alpha-new"), trust_for("alpha-old","alpha-new"))
        before=reg.artifact_loaders.execution_calls; out=NeuralCapabilityVM(reg).run(task(impl)).final_output
        return {"observed":"completed","loader_calls":reg.artifact_loaders.execution_calls-before,"output":out,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "revocation_after_active_cache_stops_preloader":
        reg, impl = build_registry(); trust=trust_for("alpha-old"); attach(reg, impl, chain_for(reg, impl), trust); vm=NeuralCapabilityVM(reg)
        vm.run(task(impl))  # establish active generation and cached bytes first
        trust.revoke_key("publisher.alpha","alpha-2026a")
        before=reg.artifact_loaders.execution_calls
        try:
            vm.run(task(impl)); observed="completed"; status=None
        except ExecutionFailed as exc:
            observed="failed"; status=exc.status
        return {"observed":observed,"loader_calls":reg.artifact_loaders.execution_calls-before,"status":status,"active_generation_preexisted":True,"verified_chains":reg.publisher_trust.verified_chains}

    if case_id == "untrusted_primary_fallbacks_to_trusted":
        reg=CapabilityRegistry(); primary=register_candidate(reg,"primary","v1"); alternate=register_candidate(reg,"alternate","v2")
        reg.publisher_trust=trust_for("alpha-old")
        reg.require_publisher_chain("primary",chain_for(reg,primary,capability_signer="unknown",implementation_signer="unknown"))
        reg.require_publisher_chain("alternate",chain_for(reg,alternate))
        before=reg.artifact_loaders.execution_calls
        report=NeuralCapabilityVM(reg).run(task(primary,fallback_impls=(alternate,)))
        return {"observed":"fallback_completed" if report.steps["probe"].selected_capability=="alternate" else "completed","loader_calls":reg.artifact_loaders.execution_calls-before,"selected":report.steps["probe"].selected_capability,"verified_chains":reg.publisher_trust.verified_chains}

    raise ValueError(case_id)


def main() -> None:
    ap=argparse.ArgumentParser(); ap.add_argument("--output",required=True); args=ap.parse_args()
    raw=CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        obs=run_case(case["id"])
        passed=obs["observed"]==case["expected"] and obs["loader_calls"]==case["expected_loader_calls"]
        rows.append({**case,**obs,"passed":passed})
    report={
        "experiment":33,
        "corpus_sha256":hashlib.sha256(raw).hexdigest(),
        "total":len(rows),
        "passed":sum(r["passed"] for r in rows),
        "pre_loader_nonexecution_cases":sum(r["expected"]=="failed" and r["expected_loader_calls"]==0 for r in rows),
        "loader_calls_in_nonexecution_cases":sum(r["loader_calls"] for r in rows if r["expected"]=="failed" and r["expected_loader_calls"]==0),
        "fallback_cases":1,
        "fallback_successes":sum(r["id"]=="untrusted_primary_fallbacks_to_trusted" and r["passed"] for r in rows),
        "revocation_after_cache_cases":1,
        "revocation_after_cache_blocked":sum(r["id"]=="revocation_after_active_cache_stops_preloader" and r["passed"] for r in rows),
        "verified_chains":sum(r.get("verified_chains",0) for r in rows),
        "model_calls":0,
        "results":rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))


if __name__ == "__main__":
    main()
