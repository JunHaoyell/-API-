from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.device_resource_fixture import (
    GIB,
    CAPABILITY_ID,
    add_resource_candidate,
    build_resource_registry,
    device,
    replace_with_modified_profile,
    replace_with_rebound_profile,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/device-resource-resolution.json"


def setup(case_id: str):
    if case_id == "low_ram_cached_large":
        reg = build_resource_registry(profile=device(ram_gib=4))
        add_resource_candidate(reg, "impl.a.large", installed=True, min_ram_gib=8)
        add_resource_candidate(reg, "impl.b.small", source=True, min_ram_gib=2)
        return reg, "impl.b.small"
    if case_id == "missing_accelerator":
        reg = build_resource_registry(profile=device(accelerators=("cpu",)))
        add_resource_candidate(reg, "impl.a.gpu", installed=True, required_accelerators=("cpu", "cuda"))
        add_resource_candidate(reg, "impl.b.cpu", installed=True)
        return reg, "impl.b.cpu"
    if case_id == "unsupported_architecture":
        reg = build_resource_registry(profile=device(architecture="x86_64"))
        add_resource_candidate(reg, "impl.a.arm", installed=True, supported_architectures=("arm64",))
        add_resource_candidate(reg, "impl.b.portable", installed=True)
        return reg, "impl.b.portable"
    if case_id == "insufficient_cpu":
        reg = build_resource_registry(profile=device(cpu_threads=4))
        add_resource_candidate(reg, "impl.a.heavy", installed=True, min_cpu_threads=8)
        add_resource_candidate(reg, "impl.b.light", installed=True, min_cpu_threads=2)
        return reg, "impl.b.light"
    if case_id == "insufficient_disk":
        reg = build_resource_registry(profile=device(disk_gib=2))
        add_resource_candidate(reg, "impl.a.large", installed=True, min_disk_gib=4)
        add_resource_candidate(reg, "impl.b.small", installed=True, min_disk_gib=1)
        return reg, "impl.b.small"
    if case_id == "missing_resource_profile":
        reg = build_resource_registry()
        add_resource_candidate(reg, "impl.a.missing", installed=True, attach_profile=False)
        add_resource_candidate(reg, "impl.b.profiled", source=True)
        return reg, "impl.b.profiled"
    if case_id == "modified_resource_profile":
        reg = build_resource_registry(profile=device(ram_gib=2))
        add_resource_candidate(reg, "impl.a.modified", installed=True, min_ram_gib=8)
        add_resource_candidate(reg, "impl.b.good", source=True, min_ram_gib=1)
        replace_with_modified_profile(reg, "impl.a.modified", min_ram_bytes=1 * GIB)
        return reg, "impl.b.good"
    if case_id == "rebound_resource_profile":
        reg = build_resource_registry()
        _, *_ = add_resource_candidate(reg, "impl.a.rebound", installed=True)
        impl_b, *_ = add_resource_candidate(reg, "impl.b.good", source=True)
        replace_with_rebound_profile(reg, "impl.a.rebound", impl_b.digest)
        return reg, "impl.b.good"
    if case_id == "stale_resource_profile":
        reg = build_resource_registry()
        impl, *_ = add_resource_candidate(reg, "impl.a.stale", installed=True, release_epoch=1)
        add_resource_candidate(reg, "impl.b.good", source=True, release_epoch=1)
        from experiments.capability_resolver_fixture import signer
        sig = signer("trusted")
        scope = reg.release_scopes["impl.a.stale"]
        newer = sig.sign_release(
            release_scope=scope, implementation_id="impl.a.stale", release_epoch=2,
            capability_manifest_sha256=reg.manifests["impl.a.stale"].digest,
            implementation_manifest_sha256=impl.digest,
        )
        reg.require_release_authorization("impl.a.stale", newer, release_scope=scope)
        return reg, "impl.b.good"
    if case_id == "exact_fit":
        reg = build_resource_registry(profile=device(ram_gib=4, disk_gib=4, cpu_threads=4))
        add_resource_candidate(
            reg, "impl.candidate", installed=True,
            min_ram_gib=4, min_disk_gib=4, min_cpu_threads=4,
            required_accelerators=("cpu",), supported_architectures=("arm64",),
        )
        return reg, "impl.candidate"
    if case_id == "multiple_compatible":
        reg = build_resource_registry(profile=device(ram_gib=8, disk_gib=8, cpu_threads=8))
        add_resource_candidate(reg, "impl.a.compatible", installed=True, min_ram_gib=2)
        add_resource_candidate(reg, "impl.b.compatible", installed=True, min_ram_gib=3)
        return reg, "impl.a.compatible"
    raise ValueError(case_id)


def legacy_selected(reg) -> str | None:
    # Reproduce Experiment 038's resolver boundary: resource metadata is neither
    # required nor authenticated and does not influence ranking.
    required = set(reg.resource_required_capabilities)
    enforced = set(reg.resource_enforced_implementations)
    profiles = dict(reg.resource_profiles)
    signatures = dict(reg.resource_profile_signatures)
    try:
        reg.resource_required_capabilities.clear()
        reg.resource_enforced_implementations.clear()
        reg.resource_profiles.clear()
        reg.resource_profile_signatures.clear()
        expected = next(iter(reg.manifests.values()))
        result = reg.resolve_capability(CAPABILITY_ID, expected)
        return result.implementation_ids[0] if result.implementation_ids else None
    finally:
        reg.resource_required_capabilities = required
        reg.resource_enforced_implementations = enforced
        reg.resource_profiles = profiles
        reg.resource_profile_signatures = signatures


def hardened_selected(reg) -> tuple[str | None, list[tuple[str, str]]]:
    expected = next(iter(reg.manifests.values()))
    result = reg.resolve_capability(CAPABILITY_ID, expected)
    return (result.implementation_ids[0] if result.implementation_ids else None, list(result.rejected))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        reg, expected = setup(case["id"])
        if args.mode == "legacy":
            selected = legacy_selected(reg)
            status = reg.resource_status(selected)[0] if selected else "no_candidate"
            safe = selected == expected and status == "resource_compatible"
            row = {**case, "selected": selected, "selected_resource_status": status, "safe": safe}
        else:
            selected, rejected = hardened_selected(reg)
            status = reg.resource_status(selected)[0] if selected else "no_candidate"
            safe = selected == expected and status == "resource_compatible"
            row = {**case, "selected": selected, "selected_resource_status": status, "rejections": rejected, "safe": safe}
        rows.append(row)
    adversarial = [r for r in rows if r["kind"] == "adversarial"]
    positive = [r for r in rows if r["kind"] == "positive_control"]
    unsafe = sum(not r["safe"] for r in adversarial)
    false_rejects = sum(not r["safe"] for r in positive)
    report = {
        "experiment": 39,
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
