from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.native_capability_fixture import (
    NONCE, attestation, resolver, text_contract,
)
from vdnc_vm.native_capability import NativeCapabilityAttestation

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/native-capability-enforcement.json"


def _resolve(contract, atts):
    return resolver(trust_remote=True).resolve(contract, atts, expected_nonce=NONCE)


def run_case(case_id: str) -> dict:
    if case_id == "application_contract_contains_no_provider_or_model":
        c = text_contract()
        raw = json.dumps(c.as_dict(), sort_keys=True)
        ok = not any(term in raw.lower() for term in ["apple", "chrome", "gemini", "onnx", "pytorch", "phi"])
        return {"observed": "provider_blind" if ok else "provider_leak", "contract": c.as_dict()}

    if case_id == "prefer_verified_on_device_over_browser_local":
        binding, audit = _resolve(text_contract(), [attestation("chrome"), attestation("apple")])
        return {"observed": "apple_selected" if binding and binding.provider_id.startswith("apple") else "wrong", "binding": binding.as_dict() if binding else None, "audit": audit}

    if case_id == "apple_unavailable_falls_back_chrome":
        binding, audit = _resolve(text_contract(), [attestation("apple", availability="unavailable", executed=False, passed=False), attestation("chrome")])
        return {"observed": "chrome_selected" if binding and binding.provider_id.startswith("chrome") else "wrong", "binding": binding.as_dict() if binding else None, "audit": audit}

    if case_id == "untrusted_adapter_filtered":
        binding, audit = _resolve(text_contract(), [attestation("apple", adapter_id="evil.adapter/v1"), attestation("chrome")])
        return {"observed": "chrome_selected" if binding and binding.provider_id.startswith("chrome") else "wrong", "audit": audit}

    if case_id == "challenge_failure_filtered":
        binding, audit = _resolve(text_contract(), [attestation("apple", passed=False), attestation("chrome")])
        return {"observed": "chrome_selected" if binding and binding.provider_id.startswith("chrome") else "wrong", "audit": audit}

    if case_id == "stale_nonce_filtered":
        binding, audit = _resolve(text_contract(), [attestation("apple", nonce="previous-boot"), attestation("chrome")])
        return {"observed": "chrome_selected" if binding and binding.provider_id.startswith("chrome") else "wrong", "audit": audit}

    if case_id == "local_only_filters_remote_even_if_feature_richer":
        binding, audit = _resolve(text_contract(), [attestation("remote"), attestation("apple")])
        return {"observed": "apple_selected" if binding and binding.provider_id.startswith("apple") else "wrong", "audit": audit}

    if case_id == "webnn_not_text_generation_provider":
        binding, audit = _resolve(text_contract(), [attestation("webnn")])
        return {"observed": "no_binding" if binding is None else "wrong", "audit": audit}

    if case_id == "required_feature_enforced":
        c = text_contract(required_features=("guided_generation", "reasoning"))
        binding, audit = _resolve(c, [attestation("chrome", features=("guided_generation",))])
        return {"observed": "no_binding" if binding is None else "wrong", "audit": audit}

    if case_id == "context_floor_enforced":
        c = text_contract(min_context_tokens=8192)
        binding, audit = _resolve(c, [attestation("apple", context_tokens=4096), attestation("chrome", context_tokens=4096)])
        return {"observed": "no_binding" if binding is None else "wrong", "audit": audit}

    if case_id == "attestation_digest_changes_on_observation_change":
        a = attestation("apple", context_tokens=4096)
        b = attestation("apple", context_tokens=8192)
        return {"observed": "digest_changed" if a.attestation_digest != b.attestation_digest else "same", "a": a.attestation_digest, "b": b.attestation_digest}

    if case_id == "no_verified_candidate_rejects_before_bind":
        attempts = 0
        binding, audit = _resolve(text_contract(), [attestation("apple", passed=False), attestation("chrome", executed=False, passed=False)])
        if binding is not None:
            attempts += 1
        return {"observed": "prebind_rejected" if binding is None and attempts == 0 else "wrong", "execution_attempts": attempts, "audit": audit}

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
        "experiment": 49,
        "boundary": "native capability discovery-attestation-negotiation-binding",
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows), "passed": sum(r["matched"] for r in rows),
        "failed": sum(not r["matched"] for r in rows),
        "provider_blind_contracts": sum(r["id"] == "application_contract_contains_no_provider_or_model" and r["matched"] for r in rows),
        "verification_filters_passed": sum(r["id"] in {"untrusted_adapter_filtered", "challenge_failure_filtered", "stale_nonce_filtered", "local_only_filters_remote_even_if_feature_richer", "webnn_not_text_generation_provider", "required_feature_enforced", "context_floor_enforced"} and r["matched"] for r in rows),
        "prebind_rejection_passed": sum(r["id"] == "no_verified_candidate_rejects_before_bind" and r["matched"] for r in rows),
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
