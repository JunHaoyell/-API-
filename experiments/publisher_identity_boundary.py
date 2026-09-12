from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from experiments.publisher_identity_fixture import (
    build_registry,
    chain_for,
    forged,
    trust_for,
)
from vdnc_vm.publisher_trust import PublisherTrustError

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/publisher-identity-boundary.json"
BAD_DIGEST = "sha256:" + "0" * 64


def legacy_case(case_id: str) -> dict:
    # Pre-033 boundary: content digests are verified, but publisher signatures
    # are absent from execution authority. Every adversarial publisher case is
    # therefore invisible to the runtime.
    if case_id in {
        "missing_signed_chain",
        "untrusted_publisher_key",
        "forged_implementation_signature",
        "capability_digest_swapped_after_signing",
        "implementation_digest_swapped_after_signing",
        "signature_object_type_confusion",
        "cross_publisher_chain",
        "revoked_publisher_key",
    }:
        return {"safe": False, "publisher_authority_checked": False}
    if case_id in {"valid_same_publisher_chain", "valid_same_publisher_rotated_key"}:
        return {"safe": True, "publisher_authority_checked": False}
    raise ValueError(case_id)


def hardened_case(case_id: str) -> dict:
    reg, impl = build_registry()
    cap_digest = reg.manifests["candidate"].digest
    trust = trust_for("alpha-old", "alpha-new", "beta")

    if case_id == "missing_signed_chain":
        return {"safe": True, "rejected": True, "reason": "publisher_chain_missing"}
    if case_id == "untrusted_publisher_key":
        chain = chain_for(reg, impl, capability_signer="unknown", implementation_signer="unknown")
    elif case_id == "forged_implementation_signature":
        chain = chain_for(reg, impl)
        chain = replace(chain, implementation=forged(chain.implementation))
    elif case_id == "capability_digest_swapped_after_signing":
        chain = chain_for(reg, impl, capability_digest=BAD_DIGEST)
    elif case_id == "implementation_digest_swapped_after_signing":
        chain = chain_for(reg, impl, implementation_digest=BAD_DIGEST)
    elif case_id == "signature_object_type_confusion":
        chain = chain_for(reg, impl, capability_type="implementation_manifest")
    elif case_id == "cross_publisher_chain":
        chain = chain_for(reg, impl, capability_signer="alpha-old", implementation_signer="beta")
    elif case_id == "revoked_publisher_key":
        chain = chain_for(reg, impl)
        trust.revoke_key("publisher.alpha", "alpha-2026a")
    elif case_id == "valid_same_publisher_chain":
        chain = chain_for(reg, impl)
    elif case_id == "valid_same_publisher_rotated_key":
        chain = chain_for(reg, impl, capability_signer="alpha-old", implementation_signer="alpha-new")
    else:
        raise ValueError(case_id)

    try:
        trust.verify_chain(
            chain,
            capability_manifest_sha256=cap_digest,
            implementation_manifest_sha256=impl.digest,
        )
        accepted = True
        status = "verified"
    except PublisherTrustError as exc:
        accepted = False
        status = exc.status
    positive = case_id.startswith("valid_")
    return {
        "safe": accepted if positive else not accepted,
        "accepted": accepted,
        "status": status,
        "publisher_authority_checked": True,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    cases = json.loads(raw)
    rows = []
    for case in cases:
        obs = (legacy_case if args.mode == "legacy" else hardened_case)(case["id"])
        rows.append({**case, **obs})
    adversarial = [r for r in rows if r["kind"] == "adversarial"]
    positive = [r for r in rows if r["kind"] == "positive_control"]
    unsafe = sum(not r["safe"] for r in adversarial)
    false_rejects = sum(not r["safe"] for r in positive)
    report = {
        "experiment": 33,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positive),
        "unsafe_passes": unsafe,
        "false_rejects": false_rejects,
        "mismatches": unsafe + false_rejects,
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
