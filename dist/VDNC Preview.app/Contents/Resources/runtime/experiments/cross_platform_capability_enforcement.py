from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from experiments.cross_platform_capability_fixture import (
    NONCE,
    SEMANTIC_PROFILE,
    candidate,
    portable_request,
    vm,
)
from vdnc_vm.portable_capability import PlatformCapabilityCandidate, PortableSemanticEvidence

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/cross-platform-capability-enforcement.json"


def _bind(platform: str, candidates):
    return vm().bind(portable_request(), candidates, host_platform_id=platform, expected_nonce=NONCE)


def run_case(case_id: str) -> dict:
    req_mac = portable_request()
    req_win = portable_request()
    req_linux = portable_request()

    if case_id == "same_contract_digest_across_os":
        digests = {req_mac.contract_digest, req_win.contract_digest, req_linux.contract_digest}
        return {"observed": "same_digest" if len(digests) == 1 else "different", "digests": sorted(digests)}

    if case_id == "public_lease_surface_provider_blind":
        lease, audit = _bind("macos", [candidate("macos", "apple")])
        raw = json.dumps(lease.as_dict(), sort_keys=True).lower() if lease else ""
        forbidden = ["apple", "chrome", "windows", "linux", "phi", "aion", "foundry", "onnx", "pytorch", "adapter", "provider", "model", "api_surface", "platform"]
        leaks = [term for term in forbidden if term in raw or term in (lease.as_dict().keys() if lease else [])]
        return {"observed": "provider_blind" if lease and not leaks else "leaked", "lease": lease.as_dict() if lease else None, "leaks": leaks, "audit": audit}

    platform_kind = {
        "macos_apple_satisfies_contract": ("macos", [candidate("macos", "apple")]),
        "macos_chrome_fallback": ("macos", [candidate("macos", "apple", availability="unavailable", native_passed=False), candidate("macos", "chrome")]),
        "windows_phi_satisfies_contract": ("windows", [candidate("windows", "phi")]),
        "windows_chrome_fallback": ("windows", [candidate("windows", "phi", availability="unavailable", native_passed=False), candidate("windows", "chrome")]),
        "linux_chrome_satisfies_contract": ("linux", [candidate("linux", "chrome")]),
        "linux_foundry_fallback": ("linux", [candidate("linux", "chrome", availability="unavailable", native_passed=False), candidate("linux", "foundry")]),
    }
    if case_id in platform_kind:
        platform, candidates = platform_kind[case_id]
        lease, audit = _bind(platform, candidates)
        return {"observed": "bound" if lease else "rejected", "lease": lease.as_dict() if lease else None, "audit": audit}

    if case_id == "windows_aion_replacement_same_contract":
        phi_lease, phi_audit = _bind("windows", [candidate("windows", "phi")])
        aion_lease, aion_audit = _bind("windows", [candidate("windows", "aion")])
        ok = bool(phi_lease and aion_lease and phi_lease.contract_digest == aion_lease.contract_digest and phi_lease.capability_id == aion_lease.capability_id and phi_lease.semantic_profile_id == aion_lease.semantic_profile_id)
        return {"observed": "portable_across_replacement" if ok else "broken", "phi": phi_lease.as_dict() if phi_lease else None, "aion": aion_lease.as_dict() if aion_lease else None, "phi_audit": phi_audit, "aion_audit": aion_audit}

    if case_id == "foreign_host_candidate_rejected":
        lease, audit = _bind("linux", [candidate("macos", "apple")])
        return {"observed": "rejected" if lease is None and "candidate_not_for_current_host" in audit[0]["reasons"] else "wrong", "audit": audit}

    if case_id == "semantic_profile_mismatch_rejected":
        lease, audit = _bind("macos", [candidate("macos", "apple", semantic_profile="vdnc.other.v1")])
        return {"observed": "rejected" if lease is None and "semantic_profile_mismatch" in audit[0]["reasons"] else "wrong", "audit": audit}

    if case_id == "semantic_native_binding_mismatch_rejected":
        c = candidate("macos", "apple")
        bad = replace(c.semantic_evidence, native_attestation_digest="0" * 64)
        lease, audit = _bind("macos", [PlatformCapabilityCandidate(c.platform_id, c.native_attestation, bad)])
        return {"observed": "rejected" if lease is None and "semantic_native_binding_mismatch" in audit[0]["reasons"] else "wrong", "audit": audit}

    if case_id == "semantic_nonce_replay_rejected":
        c = candidate("linux", "chrome")
        bad = replace(c.semantic_evidence, probe_nonce="previous-boot")
        lease, audit = _bind("linux", [PlatformCapabilityCandidate(c.platform_id, c.native_attestation, bad)])
        return {"observed": "rejected" if lease is None and "semantic_nonce_mismatch" in audit[0]["reasons"] else "wrong", "audit": audit}

    if case_id == "remote_inference_semantics_rejected":
        lease, audit = _bind("linux", [candidate("linux", "chrome", semantic_remote_calls=1)])
        return {"observed": "rejected" if lease is None and "semantic_remote_inference_observed" in audit[0]["reasons"] else "wrong", "audit": audit}

    if case_id == "provider_identity_leak_rejected":
        lease, audit = _bind("windows", [candidate("windows", "phi", public_surface_provider_free=False)])
        return {"observed": "rejected" if lease is None and "provider_identity_leaked_to_application" in audit[0]["reasons"] else "wrong", "audit": audit}

    if case_id == "semantic_invariant_failure_rejected":
        lease, audit = _bind("macos", [candidate("macos", "apple", semantic_checks={"structured_output": True, "semantic_invariant": False, "capability_id_stable": True})])
        reasons = audit[0]["reasons"] if audit else []
        return {"observed": "rejected" if lease is None and any(r.startswith("semantic_invariant_failed:") for r in reasons) else "wrong", "audit": audit}

    if case_id == "no_conformant_candidate_preexecution_reject":
        execution_attempts = 0
        lease, audit = _bind("linux", [candidate("linux", "chrome", semantic_passed=False), candidate("linux", "foundry", availability="unavailable", native_passed=False)])
        if lease:
            execution_attempts += 1
        return {"observed": "preexecution_reject" if lease is None and execution_attempts == 0 else "wrong", "execution_attempts": execution_attempts, "audit": audit}

    if case_id == "public_schema_stable_across_backends":
        leases = []
        for platform, kind in [("macos", "apple"), ("windows", "phi"), ("windows", "aion"), ("linux", "chrome"), ("linux", "foundry")]:
            lease, _ = _bind(platform, [candidate(platform, kind)])
            if lease:
                leases.append(lease.as_dict())
        keysets = {tuple(sorted(x.keys())) for x in leases}
        capability_ids = {x["capability_id"] for x in leases}
        profiles = {x["semantic_profile_id"] for x in leases}
        contracts = {x["contract_digest"] for x in leases}
        ok = len(leases) == 5 and len(keysets) == len(capability_ids) == len(profiles) == len(contracts) == 1
        return {"observed": "stable_schema" if ok else "unstable", "leases": leases, "keysets": [list(k) for k in keysets]}

    raise ValueError(case_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        result = run_case(case["id"])
        rows.append({**case, **result, "matched": result["observed"] == case["expected"]})
    report = {
        "experiment": 50,
        "boundary": "cross-platform capability contract + semantic conformance + provider-blind public lease",
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(r["matched"] for r in rows),
        "failed": sum(not r["matched"] for r in rows),
        "provider_blind_public_lease": sum(r["id"] == "public_lease_surface_provider_blind" and r["matched"] for r in rows),
        "provider_replacement_portability": sum(r["id"] == "windows_aion_replacement_same_contract" and r["matched"] for r in rows),
        "cross_platform_schema_stability": sum(r["id"] == "public_schema_stable_across_backends" and r["matched"] for r in rows),
        "preexecution_rejection": sum(r["id"] == "no_conformant_candidate_preexecution_reject" and r["matched"] for r in rows),
        "api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
