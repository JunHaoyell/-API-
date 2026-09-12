from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from experiments.capability_resolver_fixture import signer
from experiments.runtime_budget_fixture import (
    MIB,
    abstract_task,
    add_budget_candidate,
    build_budget_registry,
    measurement,
    replace_with_modified_budget,
    replace_with_rebound_budget,
    set_scripted_measurements,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/runtime-budget-enforcement.json"


def setup(case_id: str):
    reg = build_budget_registry()
    bad = "impl.a.badx"
    good = "impl.b.good"
    if case_id in {"rss_overrun", "wall_overrun", "cpu_overrun"}:
        add_budget_candidate(reg, bad, installed=True, min_ram_gib=1)
        add_budget_candidate(reg, good, installed=True, min_ram_gib=2)
        first = {
            "rss_overrun": measurement(rss_mib=16, wall_ms=5, cpu_ms=2),
            "wall_overrun": measurement(rss_mib=1, wall_ms=100, cpu_ms=2),
            "cpu_overrun": measurement(rss_mib=1, wall_ms=5, cpu_ms=100),
        }[case_id]
        set_scripted_measurements(reg, first, measurement())
        return reg
    if case_id == "missing_budget_profile":
        add_budget_candidate(reg, bad, installed=True, min_ram_gib=1, attach_budget=False)
        add_budget_candidate(reg, good, installed=True, min_ram_gib=2)
        set_scripted_measurements(reg, measurement())
        return reg
    if case_id == "modified_budget_profile":
        add_budget_candidate(reg, bad, installed=True, min_ram_gib=1)
        add_budget_candidate(reg, good, installed=True, min_ram_gib=2)
        replace_with_modified_budget(reg, bad, max_peak_rss_delta_bytes=128 * MIB)
        set_scripted_measurements(reg, measurement())
        return reg
    if case_id == "rebound_budget_profile":
        add_budget_candidate(reg, bad, installed=True, min_ram_gib=1)
        impl_good, *_ = add_budget_candidate(reg, good, installed=True, min_ram_gib=2)
        replace_with_rebound_budget(reg, bad, impl_good.digest)
        set_scripted_measurements(reg, measurement())
        return reg
    if case_id == "stale_budget_profile":
        impl, *_ = add_budget_candidate(reg, bad, installed=True, min_ram_gib=1, release_epoch=1)
        add_budget_candidate(reg, good, installed=True, min_ram_gib=2, release_epoch=1)
        s = signer("trusted")
        scope = reg.release_scopes[bad]
        newer = s.sign_release(
            release_scope=scope,
            implementation_id=bad,
            release_epoch=2,
            capability_manifest_sha256=reg.manifests[bad].digest,
            implementation_manifest_sha256=impl.digest,
        )
        reg.require_release_authorization(bad, newer, release_scope=scope)
        resource = replace(reg.resource_profiles[bad], release_epoch=2)
        reg.require_resource_profile(bad, resource, s.sign("resource_profile", resource.digest))
        set_scripted_measurements(reg, measurement())
        return reg
    if case_id == "wrong_publisher_budget":
        add_budget_candidate(reg, bad, installed=True, min_ram_gib=1)
        add_budget_candidate(reg, good, installed=True, min_ram_gib=2)
        profile = reg.runtime_budget_profiles[bad]
        alt = signer("wrong-budget")
        reg.publisher_trust.trust_key(alt.publisher_id, alt.key_id, alt.public_key_bytes)
        reg.runtime_budget_signatures[bad] = alt.sign("runtime_budget_profile", profile.digest)
        set_scripted_measurements(reg, measurement())
        return reg
    if case_id == "within_budget":
        add_budget_candidate(reg, "impl.a.fit", installed=True, min_ram_gib=1)
        set_scripted_measurements(reg, measurement(rss_mib=2, wall_ms=10, cpu_ms=5))
        return reg
    if case_id == "two_valid_candidates":
        add_budget_candidate(reg, "impl.a.fit", installed=True, min_ram_gib=1)
        add_budget_candidate(reg, "impl.b.safe", installed=True, min_ram_gib=2)
        set_scripted_measurements(reg, measurement(rss_mib=2, wall_ms=10, cpu_ms=5))
        return reg
    raise ValueError(case_id)


def legacy_selected(reg) -> tuple[str | None, str | None]:
    required = set(reg.runtime_budget_required_capabilities)
    enforced = set(reg.runtime_budget_enforced_implementations)
    profiles = dict(reg.runtime_budget_profiles)
    signatures = dict(reg.runtime_budget_signatures)
    try:
        reg.runtime_budget_required_capabilities.clear()
        reg.runtime_budget_enforced_implementations.clear()
        reg.runtime_budget_profiles.clear()
        reg.runtime_budget_signatures.clear()
        try:
            report = NeuralCapabilityVM(reg).run(abstract_task())
            return report.steps["probe"].selected_capability, None
        except ExecutionFailed as exc:
            return None, exc.status
    finally:
        reg.runtime_budget_required_capabilities = required
        reg.runtime_budget_enforced_implementations = enforced
        reg.runtime_budget_profiles = profiles
        reg.runtime_budget_signatures = signatures


def hardened_selected(reg) -> tuple[str | None, str | None]:
    try:
        report = NeuralCapabilityVM(reg).run(abstract_task())
        return report.steps["probe"].selected_capability, None
    except ExecutionFailed as exc:
        return None, exc.status


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    cases = json.loads(raw)
    rows = []
    for case in cases:
        reg = setup(case["id"])
        selected, status = legacy_selected(reg) if args.mode == "legacy" else hardened_selected(reg)
        matched = selected == case["expected"]
        rows.append({**case, "selected": selected, "status": status, "matched": matched})
    adversarial = [row for row in rows if row["adversarial"]]
    positive = [row for row in rows if not row["adversarial"]]
    report = {
        "experiment": 40,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positive),
        "unsafe_passes": sum(not row["matched"] for row in adversarial),
        "false_rejects": sum(not row["matched"] for row in positive),
        "mismatches": sum(not row["matched"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
