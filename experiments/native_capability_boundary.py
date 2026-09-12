from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.native_capability_fixture import (
    APPLE_ADAPTER, CHROME_ADAPTER, NONCE, attestation, resolver, text_contract,
)
from vdnc_vm.native_capability import NativeCapabilityAttestation, NativeCapabilityTrustStore, NativeCapabilityVerifier, NativeCapabilityResolver

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/native-capability-boundary.json"


def _selected(atts) -> str:
    binding, _ = resolver().resolve(text_contract(), atts, expected_nonce=NONCE)
    if not binding:
        return "rejected"
    if binding.provider_id.startswith("apple"):
        return "apple_selected"
    if binding.provider_id.startswith("chrome"):
        return "chrome_selected"
    return "unexpected_selected"


def run_case(case_id: str, mode: str) -> str:
    hardened = mode == "hardened"
    if case_id == "application_names_provider":
        return "abstract_capability" if hardened else "chrome.language-model"
    if not hardened:
        # Deliberately weak legacy integration trusts provider names/static declarations and readiness labels.
        if case_id in {
            "provider_declaration_without_probe", "untrusted_adapter_claims_capability", "stale_probe_replay",
            "remote_provider_for_local_contract", "webnn_misclassified_as_text_model", "challenge_failure",
            "downloadable_treated_as_ready",
        }:
            return "accepted"
        if case_id == "apple_verified_positive":
            return "apple_selected"
        if case_id == "chrome_verified_positive":
            return "chrome_selected"

    if case_id == "provider_declaration_without_probe":
        return _selected([attestation("apple", live=False)])
    if case_id == "untrusted_adapter_claims_capability":
        return _selected([attestation("apple", adapter_id="evil.adapter/v1")])
    if case_id == "stale_probe_replay":
        return _selected([attestation("apple", nonce="old-nonce")])
    if case_id == "remote_provider_for_local_contract":
        # Trusting an adapter is not the same as trusting its locality.
        vr = NativeCapabilityResolver(NativeCapabilityVerifier(NativeCapabilityTrustStore(["vdnc.adapter.remote-test/v1"])))
        binding, _ = vr.resolve(text_contract(), [attestation("remote")], expected_nonce=NONCE)
        return "rejected" if binding is None else "accepted"
    if case_id == "webnn_misclassified_as_text_model":
        return _selected([attestation("webnn")])
    if case_id == "challenge_failure":
        return _selected([attestation("apple", passed=False)])
    if case_id == "downloadable_treated_as_ready":
        return _selected([attestation("chrome", availability="downloadable", executed=False, passed=False, offline=False)])
    if case_id == "apple_verified_positive":
        return _selected([attestation("apple")])
    if case_id == "chrome_verified_positive":
        return _selected([attestation("chrome")])
    raise ValueError(case_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        observed = run_case(case["id"], args.mode)
        rows.append({**case, "observed": observed, "matched": observed == case["expected"]})
    adversarial = [r for r in rows if r["adversarial"]]
    positives = [r for r in rows if not r["adversarial"]]
    report = {
        "experiment": 49,
        "mode": args.mode,
        "boundary": "provider-specific/self-declared capability" if args.mode == "legacy" else "verification-driven native capability attestation",
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows), "adversarial": len(adversarial), "positive_controls": len(positives),
        "capability_failures": sum(not r["matched"] for r in adversarial),
        "false_rejects": sum(not r["matched"] for r in positives),
        "mismatches": sum(not r["matched"] for r in rows),
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
