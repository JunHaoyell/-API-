from __future__ import annotations

import argparse
import json
from pathlib import Path

from experiments.capability_resolver_fixture import CAPABILITY_ID, add_candidate, build_registry, signer
from vdnc_vm.resource_profiles import ResourceProfile, detect_device_profile


def attach(reg, name: str, *, min_ram: int, min_disk: int, min_cpu: int) -> None:
    impl = reg.implementation_manifests[name]
    profile = ResourceProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=reg.release_authorizations[name].release_epoch,
        min_ram_bytes=max(0, int(min_ram)),
        min_free_disk_bytes=max(0, int(min_disk)),
        min_cpu_threads=max(1, int(min_cpu)),
        required_accelerators=("cpu",),
        supported_architectures=(reg.device_profile.architecture,),
    )
    sig = signer("trusted").sign("resource_profile", profile.digest)
    reg.require_resource_profile(name, profile, sig)


def run(output: str) -> dict:
    observed = detect_device_profile(".")
    reg = build_registry()
    reg.set_device_profile(observed)
    reg.require_resource_profiles_for_capability(CAPABILITY_ID)
    add_candidate(reg, "impl.local.fit", installed=True)
    add_candidate(reg, "impl.local.too-large", installed=True)
    attach(
        reg,
        "impl.local.fit",
        min_ram=min(observed.ram_bytes, 64 * 1024 * 1024),
        min_disk=min(observed.free_disk_bytes, 16 * 1024 * 1024),
        min_cpu=1,
    )
    attach(
        reg,
        "impl.local.too-large",
        min_ram=observed.ram_bytes + 1,
        min_disk=0,
        min_cpu=1,
    )
    expected = reg.manifests["impl.local.fit"]
    resolved = reg.resolve_capability(CAPABILITY_ID, expected)
    result = {
        "experiment": 39,
        "mode": "local_device_probe",
        "device": observed.as_dict(),
        "selected": resolved.implementation_ids[0] if resolved.implementation_ids else None,
        "eligible": list(resolved.implementation_ids),
        "rejections": list(resolved.rejected),
        "fit_selected": bool(resolved.implementation_ids and resolved.implementation_ids[0] == "impl.local.fit"),
        "oversized_rejected": ("impl.local.too-large", "device_ram_insufficient") in resolved.rejected,
        "model_calls": 0,
    }
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k not in {"rejections"}}, ensure_ascii=False))
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    run(args.output)


if __name__ == "__main__":
    main()
