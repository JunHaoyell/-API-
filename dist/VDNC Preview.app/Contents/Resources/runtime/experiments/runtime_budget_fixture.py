from __future__ import annotations

import hashlib
import json
import time
from dataclasses import replace

from experiments.capability_resolver_fixture import CAPABILITY_ID, signer
from experiments.device_resource_fixture import (
    GIB,
    MIB,
    abstract_task,
    add_resource_candidate,
    build_resource_registry,
    device,
    explicit_task,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactLoaderError
from vdnc_vm.publisher_trust import SignedManifestChain
from vdnc_vm.resource_profiles import ResourceProfile
from vdnc_vm.runtime_budgets import (
    RuntimeBudgetError,
    RuntimeBudgetProfile,
    RuntimeMeasurement,
    ScriptedRuntimeObserver,
)

LOADER_ID = "vdnc.runtime-load/v1"


def measurement(*, rss_mib: int = 1, wall_ms: float = 5, cpu_ms: float = 2) -> RuntimeMeasurement:
    base = 100 * MIB
    delta = rss_mib * MIB
    return RuntimeMeasurement(
        wall_millis=wall_ms,
        cpu_millis=cpu_ms,
        peak_rss_delta_bytes=delta,
        baseline_rss_bytes=base,
        peak_rss_bytes=base + delta,
    )


def budget_for(
    implementation_digest: str,
    *,
    release_epoch: int = 1,
    max_rss_mib: int = 8,
    max_wall_ms: int = 50,
    max_cpu_ms: int = 50,
) -> RuntimeBudgetProfile:
    return RuntimeBudgetProfile(
        implementation_manifest_sha256=implementation_digest,
        release_epoch=release_epoch,
        max_peak_rss_delta_bytes=max_rss_mib * MIB,
        max_wall_millis=max_wall_ms,
        max_cpu_millis=max_cpu_ms,
    )


def build_budget_registry(*, profile=None):
    reg = build_resource_registry(profile=profile or device(ram_gib=16, disk_gib=32, cpu_threads=8))
    reg.require_runtime_budgets_for_capability(CAPABILITY_ID)
    if LOADER_ID not in reg.artifact_loaders.loaders:
        reg.artifact_loaders.register(LOADER_ID, _runtime_load_loader)
    return reg


def attach_runtime_budget(
    reg,
    name: str,
    *,
    release_epoch: int = 1,
    max_rss_mib: int = 8,
    max_wall_ms: int = 50,
    max_cpu_ms: int = 50,
    signer_label: str = "trusted",
) -> RuntimeBudgetProfile:
    impl = reg.implementation_manifests[name]
    profile = budget_for(
        impl.digest,
        release_epoch=release_epoch,
        max_rss_mib=max_rss_mib,
        max_wall_ms=max_wall_ms,
        max_cpu_ms=max_cpu_ms,
    )
    s = signer(signer_label)
    reg.require_runtime_budget_profile(name, profile, s.sign("runtime_budget_profile", profile.digest))
    return profile


def add_budget_candidate(
    reg,
    name: str,
    *,
    installed: bool = True,
    source: bool = False,
    release_epoch: int = 1,
    min_ram_gib: int = 1,
    attach_budget: bool = True,
    max_rss_mib: int = 8,
    max_wall_ms: int = 50,
    max_cpu_ms: int = 50,
):
    impl, descriptor, payload, release, resource = add_resource_candidate(
        reg,
        name,
        installed=installed,
        source=source,
        release_epoch=release_epoch,
        min_ram_gib=min_ram_gib,
    )
    budget = None
    if attach_budget:
        budget = attach_runtime_budget(
            reg,
            name,
            release_epoch=release_epoch,
            max_rss_mib=max_rss_mib,
            max_wall_ms=max_wall_ms,
            max_cpu_ms=max_cpu_ms,
        )
    return impl, descriptor, payload, release, resource, budget


def replace_with_modified_budget(reg, name: str, **changes) -> RuntimeBudgetProfile:
    current = reg.runtime_budget_profiles[name]
    modified = replace(current, **changes)
    reg.runtime_budget_profiles[name] = modified
    # Keep the old detached signature on purpose.
    return modified


def replace_with_rebound_budget(reg, name: str, implementation_digest: str) -> RuntimeBudgetProfile:
    current = reg.runtime_budget_profiles[name]
    rebound = replace(current, implementation_manifest_sha256=implementation_digest)
    reg.runtime_budget_profiles[name] = rebound
    return rebound


def set_scripted_measurements(reg, *items: RuntimeMeasurement) -> ScriptedRuntimeObserver:
    observer = ScriptedRuntimeObserver(list(items))
    reg.set_runtime_observer(observer)
    return observer


def workload_payload(
    tag: str,
    *,
    allocate_mib: int = 0,
    sleep_ms: int = 0,
    cpu_ms: int = 0,
) -> bytes:
    output = "sha256:" + hashlib.sha256(tag.encode()).hexdigest()
    return json.dumps(
        {
            "program_version": LOADER_ID,
            "output": output,
            "allocate_bytes": allocate_mib * MIB,
            "sleep_millis": sleep_ms,
            "cpu_millis": cpu_ms,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def _runtime_load_loader(snapshots, step, context, feedback):
    del step, context, feedback
    if len(snapshots) != 1:
        raise ArtifactLoaderError(f"{LOADER_ID} requires exactly one artifact")
    try:
        cfg = json.loads(snapshots[0].payload.decode())
    except Exception as exc:
        raise ArtifactLoaderError(f"runtime workload artifact is invalid: {exc}") from exc
    expected = {"program_version", "output", "allocate_bytes", "sleep_millis", "cpu_millis"}
    if not isinstance(cfg, dict) or set(cfg) != expected or cfg.get("program_version") != LOADER_ID:
        raise ArtifactLoaderError("runtime workload artifact has invalid fields")
    allocate_bytes = int(cfg["allocate_bytes"])
    sleep_ms = int(cfg["sleep_millis"])
    cpu_ms = int(cfg["cpu_millis"])
    blob = bytearray(max(0, allocate_bytes))
    # Touch every page so RSS observation sees committed pages rather than a lazy mapping.
    for offset in range(0, len(blob), 4096):
        blob[offset] = (offset // 4096) & 0xFF
    cpu_deadline = time.process_time() + max(0, cpu_ms) / 1000.0
    accumulator = 1
    while time.process_time() < cpu_deadline:
        accumulator = (accumulator * 1664525 + 1013904223) & 0xFFFFFFFF
    if sleep_ms > 0:
        time.sleep(sleep_ms / 1000.0)
    # Keep the blob alive through the entire workload. Touch it once more so Python
    # cannot prove it dead before the sleep/CPU interval.
    if blob:
        blob[-1] ^= accumulator & 0x01
    return cfg["output"]


def add_real_workload_candidate(
    reg,
    name: str,
    *,
    allocate_mib: int = 0,
    sleep_ms: int = 0,
    cpu_ms: int = 0,
    release_epoch: int = 1,
    min_ram_gib: int = 1,
    max_rss_mib: int = 64,
    max_wall_ms: int = 500,
    max_cpu_ms: int = 500,
):
    payload = workload_payload(
        name, allocate_mib=allocate_mib, sleep_ms=sleep_ms, cpu_ms=cpu_ms
    )
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp040:{name}", payload,
        role="program", media_type="application/vnd.vdnc.runtime-load+json",
    )
    impl = reg.register_declared_artifact_bundle_implementation(
        name,
        artifacts=[descriptor],
        loader_id=LOADER_ID,
        contract=__import__("vdnc_vm.contracts", fromlist=["TRANSFORMER_TEXT_PROBE_CONTRACT"]).TRANSFORMER_TEXT_PROBE_CONTRACT,
        capability_id=CAPABILITY_ID,
    )
    s = signer("trusted")
    chain = SignedManifestChain(
        capability=s.sign("capability_manifest", reg.manifests[name].digest),
        implementation=s.sign("implementation_manifest", impl.digest),
    )
    reg.require_publisher_chain(name, chain)
    scope = f"vdnc.reference/runtime-budget/{name}/stable"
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
        min_ram_bytes=min_ram_gib * GIB,
        min_free_disk_bytes=1 * GIB,
        min_cpu_threads=1,
        required_accelerators=("cpu",),
        supported_architectures=("arm64", "x86_64"),
    )
    reg.require_resource_profile(name, resource, s.sign("resource_profile", resource.digest))
    budget = budget_for(
        impl.digest,
        release_epoch=release_epoch,
        max_rss_mib=max_rss_mib,
        max_wall_ms=max_wall_ms,
        max_cpu_ms=max_cpu_ms,
    )
    reg.require_runtime_budget_profile(
        name, budget, s.sign("runtime_budget_profile", budget.digest)
    )
    reg.artifacts.install(descriptor, payload)
    return impl, descriptor, release, resource, budget


class UnavailableRuntimeObserver:
    def measure(self, operation):
        del operation
        raise RuntimeBudgetError(
            "runtime measurement backend unavailable",
            status="runtime_measurement_unavailable",
        )


__all__ = [
    "CAPABILITY_ID", "GIB", "MIB", "LOADER_ID", "abstract_task", "explicit_task",
    "add_budget_candidate", "add_real_workload_candidate", "attach_runtime_budget",
    "budget_for", "build_budget_registry", "device", "measurement",
    "replace_with_modified_budget", "replace_with_rebound_budget",
    "set_scripted_measurements", "UnavailableRuntimeObserver",
]
