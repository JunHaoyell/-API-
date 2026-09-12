from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from dataclasses import replace
from pathlib import Path

from experiments.release_freshness_fixture import (
    RELEASE_SCOPE,
    make_release_registry,
    release_for,
)
from experiments.publisher_identity_fixture import chain_for, trust_for
from vdnc_vm.publisher_trust import PublisherTrustError
from vdnc_vm.release_freshness import (
    PersistentReleaseFreshnessStore,
    ReleaseFreshnessError,
    ReleaseFreshnessStore,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/release-freshness-boundary.json"


def _verify_release(reg, impl, release, trust, *, expected_scope=RELEASE_SCOPE):
    chain = chain_for(reg, impl)
    trust.verify_chain(
        chain,
        capability_manifest_sha256=reg.manifests[impl.implementation_id].digest,
        implementation_manifest_sha256=impl.digest,
    )
    trust.verify_release(
        release,
        expected_publisher_id="publisher.alpha",
        expected_release_scope=expected_scope,
        expected_implementation_id=impl.implementation_id,
        capability_manifest_sha256=reg.manifests[impl.implementation_id].digest,
        implementation_manifest_sha256=impl.digest,
    )


def legacy_case(case_id: str) -> dict:
    # Experiment 033 verifies exact publisher-signed manifests but has no signed
    # release epoch or monotonic local floor. All release freshness attacks are
    # therefore invisible to the execution authority.
    if case_id in {
        "replay_epoch_1_below_floor_5",
        "replay_epoch_4_below_floor_5",
        "rotated_old_key_epoch_3_below_floor_5",
        "new_key_epoch_4_below_floor_5",
        "same_epoch_conflicting_digest",
        "release_scope_substitution",
        "tampered_release_epoch_after_signing",
        "corrupt_persisted_floor_fails_closed",
    }:
        return {"safe": False, "freshness_checked": False}
    if case_id in {"equal_current_release_replay", "higher_release_advances"}:
        return {"safe": True, "freshness_checked": False}
    raise ValueError(case_id)


def hardened_case(case_id: str) -> dict:
    trust = trust_for("alpha-old", "alpha-new")
    floor_reg, floor_impl, floor_release = make_release_registry("v5", 5)
    freshness = ReleaseFreshnessStore()
    _verify_release(floor_reg, floor_impl, floor_release, trust)
    freshness.commit(floor_release)

    try:
        if case_id == "corrupt_persisted_floor_fails_closed":
            with tempfile.TemporaryDirectory() as root:
                persistent = PersistentReleaseFreshnessStore(root)
                path = persistent._floor_path("publisher.alpha", RELEASE_SCOPE)
                path.write_text('{"record_version":', encoding="utf-8")
                reg, impl, release = make_release_registry("v5", 5)
                _verify_release(reg, impl, release, trust)
                persistent.check(release)
            accepted = True
            status = "verified"
        else:
            if case_id == "replay_epoch_1_below_floor_5":
                reg, impl, release = make_release_registry("v1", 1)
            elif case_id == "replay_epoch_4_below_floor_5":
                reg, impl, release = make_release_registry("v4", 4)
            elif case_id == "rotated_old_key_epoch_3_below_floor_5":
                reg, impl, release = make_release_registry("v3", 3, signer="alpha-old")
            elif case_id == "new_key_epoch_4_below_floor_5":
                reg, impl, release = make_release_registry("v4-new", 4, signer="alpha-new", trust_labels=("alpha-new",))
            elif case_id == "same_epoch_conflicting_digest":
                reg, impl, release = make_release_registry("v5-conflict", 5)
            elif case_id == "release_scope_substitution":
                alt_scope = "publisher.alpha/tool.math/candidate/testing"
                reg, impl, release = make_release_registry("v5", 5)
                release = release_for(reg, impl, epoch=5, release_scope=alt_scope)
            elif case_id == "tampered_release_epoch_after_signing":
                reg, impl, release = make_release_registry("v2", 2)
                release = replace(release, release_epoch=6)
            elif case_id == "equal_current_release_replay":
                reg, impl, release = make_release_registry("v5", 5)
            elif case_id == "higher_release_advances":
                reg, impl, release = make_release_registry("v6", 6, signer="alpha-new", trust_labels=("alpha-new",))
            else:
                raise ValueError(case_id)
            _verify_release(reg, impl, release, trust)
            freshness.check(release)
            if case_id == "higher_release_advances":
                freshness.commit(release)
            accepted = True
            status = "verified"
    except (PublisherTrustError, ReleaseFreshnessError) as exc:
        accepted = False
        status = exc.status

    positive = case_id in {"equal_current_release_replay", "higher_release_advances"}
    return {
        "safe": accepted if positive else not accepted,
        "accepted": accepted,
        "status": status,
        "freshness_checked": True,
        "floor_epoch": freshness.floor("publisher.alpha", RELEASE_SCOPE).release_epoch,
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
        "experiment": 34,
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
