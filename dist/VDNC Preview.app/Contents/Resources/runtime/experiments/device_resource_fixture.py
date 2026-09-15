from __future__ import annotations

from dataclasses import replace

from experiments.capability_resolver_fixture import (
    CAPABILITY_ID,
    abstract_task,
    add_candidate,
    build_registry,
    signer,
)
from vdnc_vm.publisher_trust import SignedDigestEnvelope
from vdnc_vm.resource_profiles import DeviceProfile, ResourceProfile
from vdnc_vm.schema import TaskProgram

MIB = 1024 * 1024
GIB = 1024 * MIB


def device(
    *,
    ram_gib: int = 8,
    disk_gib: int = 32,
    cpu_threads: int = 8,
    architecture: str = "arm64",
    accelerators: tuple[str, ...] = ("cpu",),
) -> DeviceProfile:
    return DeviceProfile(
        ram_bytes=ram_gib * GIB,
        free_disk_bytes=disk_gib * GIB,
        cpu_threads=cpu_threads,
        architecture=architecture,
        accelerators=accelerators,
    )


def build_resource_registry(*, profile: DeviceProfile | None = None):
    reg = build_registry()
    reg.set_device_profile(profile or device())
    reg.require_resource_profiles_for_capability(CAPABILITY_ID)
    return reg


def add_resource_candidate(
    reg,
    name: str,
    *,
    installed: bool = False,
    source: bool = False,
    bad_source: bool = False,
    trusted: bool = True,
    release_epoch: int = 1,
    min_ram_gib: int = 1,
    min_disk_gib: int = 1,
    min_cpu_threads: int = 1,
    required_accelerators: tuple[str, ...] = ("cpu",),
    supported_architectures: tuple[str, ...] = ("arm64", "x86_64"),
    attach_profile: bool = True,
):
    impl, descriptor, payload, release = add_candidate(
        reg,
        name,
        installed=installed,
        source=source,
        bad_source=bad_source,
        trusted=trusted,
        release_epoch=release_epoch,
    )
    profile = ResourceProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=release_epoch,
        min_ram_bytes=min_ram_gib * GIB,
        min_free_disk_bytes=min_disk_gib * GIB,
        min_cpu_threads=min_cpu_threads,
        required_accelerators=required_accelerators,
        supported_architectures=supported_architectures,
    )
    if attach_profile:
        s = signer("trusted" if trusted else "untrusted")
        signature = s.sign("resource_profile", profile.digest)
        reg.require_resource_profile(name, profile, signature)
    return impl, descriptor, payload, release, profile


def replace_with_unsigned_profile(reg, name: str, profile: ResourceProfile) -> None:
    reg.resource_profiles[name] = profile
    reg.resource_profile_signatures.pop(name, None)
    reg.resource_enforced_implementations.add(name)


def replace_with_modified_profile(reg, name: str, **changes) -> ResourceProfile:
    current = reg.resource_profiles[name]
    modified = replace(current, **changes)
    reg.resource_profiles[name] = modified
    # Keep the old detached signature deliberately: resolver must reject digest mismatch.
    return modified


def replace_with_rebound_profile(reg, name: str, other_implementation_digest: str) -> ResourceProfile:
    current = reg.resource_profiles[name]
    rebound = replace(current, implementation_manifest_sha256=other_implementation_digest)
    reg.resource_profiles[name] = rebound
    # Signature no longer matters: binding failure must happen before resource influence.
    return rebound


def explicit_task(reg, name: str, text: str = "hello world") -> TaskProgram:
    return TaskProgram.from_dict(
        {
            "goal": "execute one concrete resource-bound implementation",
            "final_step": "probe",
            "steps": [
                {
                    "id": "probe",
                    "capability": name,
                    "capability_contract": reg.contracts[name].as_dict(),
                    "capability_manifest": reg.manifests[name].as_dict(),
                    "implementation_manifests": [reg.implementation_manifests[name].as_dict()],
                    "input": {"text": text},
                    "max_attempts": 1,
                    "acceptance": [{"type": "non_empty"}],
                }
            ],
        }
    )


__all__ = [
    "CAPABILITY_ID",
    "GIB",
    "MIB",
    "abstract_task",
    "add_resource_candidate",
    "build_resource_registry",
    "device",
    "explicit_task",
    "replace_with_modified_profile",
    "replace_with_rebound_profile",
    "replace_with_unsigned_profile",
]
