from __future__ import annotations

import hashlib
import json
import os
import time

from experiments.capability_resolver_fixture import CAPABILITY_ID, signer
from experiments.device_resource_fixture import GIB, build_resource_registry, device
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactLoaderError
from vdnc_vm.contracts import TRANSFORMER_TEXT_PROBE_CONTRACT
from vdnc_vm.publisher_trust import SignedManifestChain
from vdnc_vm.resource_profiles import ResourceProfile
from vdnc_vm.runtime_budgets import RuntimeBudgetProfile

MIB = 1024 * 1024
LOADER_ID = "vdnc.isolated-workload/v1"
WORKER_SIDE_EFFECTS = {"mutations": 0}


def isolated_payload(
    tag: str,
    *,
    allocate_mib: int = 0,
    sleep_ms: int = 0,
    cpu_ms: int = 0,
    crash_exit: int = 0,
    raise_error: bool = False,
    mutate_global: bool = False,
) -> bytes:
    output = "sha256:" + hashlib.sha256(tag.encode()).hexdigest()
    return json.dumps({
        "program_version": LOADER_ID,
        "output": output,
        "allocate_bytes": allocate_mib * MIB,
        "sleep_millis": sleep_ms,
        "cpu_millis": cpu_ms,
        "crash_exit": crash_exit,
        "raise_error": raise_error,
        "mutate_global": mutate_global,
    }, sort_keys=True, separators=(",", ":")).encode()


def isolated_workload_loader(snapshots, step, context, feedback):
    del step, context, feedback
    if len(snapshots) != 1:
        raise ArtifactLoaderError(f"{LOADER_ID} requires one artifact")
    try:
        cfg = json.loads(snapshots[0].payload.decode())
    except Exception as exc:
        raise ArtifactLoaderError(f"isolated workload artifact invalid: {exc}") from exc
    required = {"program_version", "output", "allocate_bytes", "sleep_millis", "cpu_millis", "crash_exit", "raise_error", "mutate_global"}
    if not isinstance(cfg, dict) or set(cfg) != required or cfg["program_version"] != LOADER_ID:
        raise ArtifactLoaderError("isolated workload artifact has invalid fields")
    if cfg["mutate_global"]:
        WORKER_SIDE_EFFECTS["mutations"] += 1
        os.environ["VDNC_EXP041_WORKER_MUTATION"] = "1"
    if cfg["crash_exit"]:
        os._exit(int(cfg["crash_exit"]))
    if cfg["raise_error"]:
        raise RuntimeError("synthetic isolated worker failure")
    blob = bytearray(max(0, int(cfg["allocate_bytes"])))
    for offset in range(0, len(blob), 4096):
        blob[offset] = (offset // 4096) & 0xFF
    deadline = time.process_time() + max(0, int(cfg["cpu_millis"])) / 1000.0
    acc = 1
    while time.process_time() < deadline:
        acc = (acc * 1103515245 + 12345) & 0x7FFFFFFF
    if int(cfg["sleep_millis"]) > 0:
        time.sleep(int(cfg["sleep_millis"]) / 1000.0)
    if blob:
        blob[-1] ^= acc & 1
    return cfg["output"]


def build_isolated_registry():
    reg = build_resource_registry(profile=device(ram_gib=16, disk_gib=32, cpu_threads=8))
    reg.require_runtime_budgets_for_capability(CAPABILITY_ID)
    reg.require_isolated_workers_for_capability(CAPABILITY_ID)
    if LOADER_ID not in reg.artifact_loaders.loaders:
        reg.artifact_loaders.register(LOADER_ID, isolated_workload_loader)
    return reg


def add_isolated_candidate(
    reg,
    name: str,
    *,
    allocate_mib: int = 0,
    sleep_ms: int = 0,
    cpu_ms: int = 0,
    crash_exit: int = 0,
    raise_error: bool = False,
    mutate_global: bool = False,
    max_rss_mib: int = 32,
    max_wall_ms: int = 500,
    max_cpu_ms: int = 500,
    min_ram_gib: int = 1,
    release_epoch: int = 1,
):
    payload = isolated_payload(
        name, allocate_mib=allocate_mib, sleep_ms=sleep_ms, cpu_ms=cpu_ms,
        crash_exit=crash_exit, raise_error=raise_error, mutate_global=mutate_global,
    )
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp041:{name}", payload,
        role="program", media_type="application/vnd.vdnc.isolated-workload+json",
    )
    impl = reg.register_declared_artifact_bundle_implementation(
        name, artifacts=[descriptor], loader_id=LOADER_ID,
        contract=TRANSFORMER_TEXT_PROBE_CONTRACT, capability_id=CAPABILITY_ID,
    )
    s = signer("trusted")
    reg.require_publisher_chain(name, SignedManifestChain(
        capability=s.sign("capability_manifest", reg.manifests[name].digest),
        implementation=s.sign("implementation_manifest", impl.digest),
    ))
    scope = f"vdnc.reference/isolated-worker/{name}/stable"
    release = s.sign_release(
        release_scope=scope, implementation_id=name, release_epoch=release_epoch,
        capability_manifest_sha256=reg.manifests[name].digest,
        implementation_manifest_sha256=impl.digest,
    )
    reg.require_release_authorization(name, release, release_scope=scope)
    resource = ResourceProfile(
        implementation_manifest_sha256=impl.digest, release_epoch=release_epoch,
        min_ram_bytes=min_ram_gib * GIB, min_free_disk_bytes=1 * GIB,
        min_cpu_threads=1, required_accelerators=("cpu",),
        supported_architectures=("arm64", "x86_64"),
    )
    reg.require_resource_profile(name, resource, s.sign("resource_profile", resource.digest))
    budget = RuntimeBudgetProfile(
        implementation_manifest_sha256=impl.digest, release_epoch=release_epoch,
        max_peak_rss_delta_bytes=max_rss_mib * MIB,
        max_wall_millis=max_wall_ms, max_cpu_millis=max_cpu_ms,
    )
    reg.require_runtime_budget_profile(name, budget, s.sign("runtime_budget_profile", budget.digest))
    reg.require_isolated_worker(name)
    reg.artifacts.install(descriptor, payload)
    return impl, descriptor, budget


def abstract_task():
    from experiments.device_resource_fixture import abstract_task as base
    return base()


def explicit_task(reg, name):
    from experiments.device_resource_fixture import explicit_task as base
    return base(reg, name)
