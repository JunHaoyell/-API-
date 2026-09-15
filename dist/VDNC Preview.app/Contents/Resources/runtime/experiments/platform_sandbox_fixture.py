from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

from experiments.capability_resolver_fixture import CAPABILITY_ID, signer
from experiments.device_resource_fixture import GIB, build_resource_registry, device
from vdnc_vm.acquisition import VerifiedArtifactAcquirer
from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.bundles import BundlePublicationRegistry
from vdnc_vm.contracts import TRANSFORMER_TEXT_PROBE_CONTRACT
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import SignedManifestChain
from vdnc_vm.resource_profiles import ResourceProfile
from vdnc_vm.runtime_budgets import RuntimeBudgetProfile

MIB = 1024 * 1024
LOADER_ID = "vdnc.mmap-io-probe/v1"


def payload(tag: str, *, size_bytes: int = 1024 * 1024) -> bytes:
    seed = hashlib.sha256(tag.encode("utf-8")).digest()
    repeats = (size_bytes + len(seed) - 1) // len(seed)
    return (seed * repeats)[:size_bytes]


def budget(*, rss_mib: int = 256, wall_ms: int = 5000, cpu_ms: int = 5000) -> RuntimeBudgetProfile:
    return RuntimeBudgetProfile(
        implementation_manifest_sha256="sha256:" + "0" * 64,
        release_epoch=1,
        max_peak_rss_delta_bytes=rss_mib * MIB,
        max_wall_millis=wall_ms,
        max_cpu_millis=cpu_ms,
    )


def direct_step(action: str, target_path: str | None = None):
    value = {"action": action}
    if target_path is not None:
        value["target_path"] = target_path
    return SimpleNamespace(id="probe", capability=CAPABILITY_ID, instruction="", input=value)


def build_hardened_registry(root: str | os.PathLike[str]):
    reg = build_resource_registry(profile=device(ram_gib=16, disk_gib=32, cpu_threads=8))
    reg.require_runtime_budgets_for_capability(CAPABILITY_ID)
    reg.require_cache_attestation_for_capability(CAPABILITY_ID)
    reg.artifacts = PersistentArtifactStore(root, enable_cache_attestation=True)
    reg.artifact_acquirer = VerifiedArtifactAcquirer(reg.artifacts, reg.artifact_sources)
    reg.bundle_publications = BundlePublicationRegistry()
    return reg


def add_hardened_candidate(
    reg,
    name: str,
    *,
    artifact_payload: bytes | None = None,
    install: bool = True,
    release_epoch: int = 1,
):
    data = artifact_payload if artifact_payload is not None else payload(name)
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp043:{name}", data,
        role="model", media_type="application/octet-stream",
    )
    impl = reg.register_declared_artifact_bundle_implementation(
        name,
        artifacts=[descriptor],
        loader_id=LOADER_ID,
        contract=TRANSFORMER_TEXT_PROBE_CONTRACT,
        capability_id=CAPABILITY_ID,
    )
    s = signer("trusted")
    reg.require_publisher_chain(name, SignedManifestChain(
        capability=s.sign("capability_manifest", reg.manifests[name].digest),
        implementation=s.sign("implementation_manifest", impl.digest),
    ))
    scope = f"vdnc.reference/platform-sandbox/{name}/stable"
    release = s.sign_release(
        release_scope=scope,
        implementation_id=name,
        release_epoch=release_epoch,
        capability_manifest_sha256=reg.manifests[name].digest,
        implementation_manifest_sha256=impl.digest,
    )
    reg.require_release_authorization(name, release, release_scope=scope)
    resource = ResourceProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=release_epoch,
        min_ram_bytes=1 * GIB,
        min_free_disk_bytes=1,
        min_cpu_threads=1,
        required_accelerators=("cpu",),
        supported_architectures=("arm64", "x86_64"),
    )
    reg.require_resource_profile(name, resource, s.sign("resource_profile", resource.digest))
    runtime_budget = RuntimeBudgetProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=release_epoch,
        max_peak_rss_delta_bytes=256 * MIB,
        max_wall_millis=5000,
        max_cpu_millis=5000,
    )
    reg.require_runtime_budget_profile(
        name, runtime_budget, s.sign("runtime_budget_profile", runtime_budget.digest)
    )
    reg.require_cache_attestation(name)
    if install:
        reg.artifacts.install(descriptor, data)
    return impl, descriptor, runtime_budget, data


def explicit_task(reg, name: str, text: str = "hello world"):
    from experiments.device_resource_fixture import explicit_task as base
    return base(reg, name, text=text)
