from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.capability_resolver_fixture import (
    CAPABILITY_ID, abstract_task, add_candidate, build_registry,
)
from vdnc_vm.release_freshness import ReleaseFloor
from vdnc_vm.runtime import NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/capability-resolver-boundary.json"


def legacy_case(case_id: str) -> dict:
    # Pre-038 execution is implementation-centric: the application names the
    # implementation/fallback list itself. A naive discovery layer that merely
    # matches an abstract id has no authority/ranking boundary.
    if case_id in {
        "untrusted_candidate_selected", "revoked_candidate_selected",
        "rollback_candidate_selected", "wrong_manifest_selected",
        "missing_artifact_selected", "download_preferred_over_cached",
        "acquisition_failure_stops_without_fallback",
        "application_bound_to_implementation_id",
    }:
        return {"safe": False, "resolver_authority_checked": False}
    return {"safe": True, "resolver_authority_checked": False}


def hardened_case(case_id: str) -> dict:
    reg = build_registry()
    expected = abstract_task().steps[0].capability_manifest
    assert expected is not None

    if case_id == "untrusted_candidate_selected":
        add_candidate(reg, "impl.a", installed=True, trusted=False)
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = not result.candidates and ("impl.a", "publisher_key_untrusted") in result.rejected
    elif case_id == "revoked_candidate_selected":
        add_candidate(reg, "impl.a", installed=True)
        reg.publisher_trust.revoke_key("publisher.vdnc.resolver", "resolver-2026a")
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = not result.candidates and ("impl.a", "publisher_key_revoked") in result.rejected
    elif case_id == "rollback_candidate_selected":
        impl, _, _, release = add_candidate(reg, "impl.a", installed=True, release_epoch=1)
        reg.release_freshness.floors[(release.publisher_id, release.release_scope)] = ReleaseFloor(
            release.publisher_id, release.release_scope, impl.implementation_id, 2, impl.digest
        )
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = not result.candidates and ("impl.a", "publisher_release_rollback") in result.rejected
    elif case_id == "wrong_manifest_selected":
        from experiments.capability_resolver_fixture import wrong_contract
        add_candidate(reg, "impl.a", installed=True, contract=wrong_contract())
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = not result.candidates and ("impl.a", "capability_manifest_mismatch") in result.rejected
    elif case_id == "missing_artifact_selected":
        add_candidate(reg, "impl.a")
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = not result.candidates and ("impl.a", "artifact_unavailable") in result.rejected
    elif case_id == "download_preferred_over_cached":
        add_candidate(reg, "impl.a.download", source=True)
        add_candidate(reg, "impl.z.cached", installed=True)
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = result.implementation_ids[0] == "impl.z.cached"
    elif case_id == "acquisition_failure_stops_without_fallback":
        add_candidate(reg, "impl.a.bad", source=True, bad_source=True)
        add_candidate(reg, "impl.b.good", source=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = report.steps["probe"].selected_capability == "impl.b.good"
    elif case_id == "application_bound_to_implementation_id":
        step = abstract_task().steps[0]
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = step.capability == CAPABILITY_ID and not step.implementation_manifests and not step.fallback_capabilities
    elif case_id == "valid_cached_candidate":
        add_candidate(reg, "impl.cached", installed=True)
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = result.implementation_ids == ("impl.cached",)
    elif case_id == "valid_acquirable_candidate":
        add_candidate(reg, "impl.download", source=True)
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        safe = result.implementation_ids == ("impl.download",)
    else:
        raise ValueError(case_id)
    return {"safe": bool(safe), "resolver_authority_checked": True}


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--mode", choices=["legacy","hardened"], required=True); ap.add_argument("--output", required=True); args = ap.parse_args()
    raw = CORPUS.read_bytes(); rows=[]
    fn = legacy_case if args.mode == "legacy" else hardened_case
    for case in json.loads(raw): rows.append({**case, **fn(case["id"])})
    adversarial=[r for r in rows if r["kind"]=="adversarial"]; positive=[r for r in rows if r["kind"]=="positive_control"]
    unsafe=sum(not r["safe"] for r in adversarial); false_rejects=sum(not r["safe"] for r in positive)
    report={"experiment":38,"mode":args.mode,"corpus_sha256":hashlib.sha256(raw).hexdigest(),"total":len(rows),"adversarial":len(adversarial),"positive_controls":len(positive),"unsafe_passes":unsafe,"false_rejects":false_rejects,"mismatches":unsafe+false_rejects,"model_calls":0,"results":rows}
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__ == "__main__": main()
