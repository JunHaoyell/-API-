from __future__ import annotations

import hashlib
import os
import struct
from functools import lru_cache

from experiments.capability_resolver_fixture import signer, trust_store
from experiments.device_resource_fixture import device
from experiments.native_backend_equivalence_fixture import _model, torch_export_model_bytes
from vdnc_vm.acquisition import VerifiedArtifactAcquirer
from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.bundles import BundlePublicationRegistry
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import TRANSFORMER_PROBE_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import SignedManifestChain
from vdnc_vm.resource_profiles import ResourceProfile
from vdnc_vm.runtime_budgets import RuntimeBudgetProfile
from vdnc_vm.schema import TaskProgram

CAPABILITY_ID = "neural.transformer.probe"
TORCH_ID = "neural.engine.a.torch-export"
C_ID = "neural.engine.b.standalone-c"
TORCH_LOADER = "vdnc.torch-export-portable-probe/v1"
C_LOADER = "vdnc.standalone-c-native-probe/v1"
MIB = 1024 * 1024


@lru_cache(maxsize=1)
def standalone_c_model_bytes() -> bytes:
    """Export the same frozen MLP weights into a tiny runtime-neutral format.

    Export-time tooling may use PyTorch to read the reference state dict, but
    execution of this artifact does not depend on PyTorch/ATen or a PyTorch
    serialization format.  The standalone C engine parses this format itself.
    """
    model = _model()
    state = model.state_dict()
    floats: list[float] = []
    for key in ("fc1.weight", "fc1.bias", "fc2.weight", "fc2.bias"):
        floats.extend(float(v) for v in state[key].detach().to(dtype=__import__('torch').float32).reshape(-1).tolist())
    if len(floats) != 44:
        raise RuntimeError(f"unexpected reference MLP parameter count: {len(floats)}")
    return b"VDNCMLP1" + struct.pack("<4I", 1, 4, 6, 2) + struct.pack("<44f", *floats)


def _semantic_digest(values: list[float] | tuple[float, ...]) -> str:
    quantized = tuple(int(round(float(v) * 1_000_000.0)) for v in values)
    return "sha256:" + hashlib.sha256(struct.pack("<2q", *quantized)).hexdigest()


def expected_values(token_ids: list[int]) -> tuple[float, float]:
    import torch
    x = torch.tensor([[float(v) / 65535.0 for v in token_ids]], dtype=torch.float32)
    with torch.inference_mode():
        out = _model()(x)[0].to(dtype=torch.float32, device="cpu").tolist()
    return float(out[0]), float(out[1])


def expected_digest(token_ids: list[int]) -> str:
    return _semantic_digest(expected_values(token_ids))


def _add_impl(
    reg: CapabilityRegistry,
    *,
    name: str,
    payload: bytes,
    loader_id: str,
    media_type: str,
    state: str,
    source_bad: bool = False,
    trusted: bool = True,
    release_epoch: int = 1,
    min_ram_bytes: int = 256 * MIB,
):
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp046:{name}", payload, role="model", media_type=media_type,
    )
    impl = reg.register_declared_artifact_bundle_implementation(
        name,
        artifacts=[descriptor],
        loader_id=loader_id,
        contract=TRANSFORMER_PROBE_CONTRACT,
        capability_id=CAPABILITY_ID,
    )
    s = signer("trusted" if trusted else "untrusted")
    reg.require_publisher_chain(name, SignedManifestChain(
        capability=s.sign("capability_manifest", reg.manifests[name].digest),
        implementation=s.sign("implementation_manifest", impl.digest),
    ))
    scope = f"vdnc.reference/independent-engine/{name}/stable"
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
        min_ram_bytes=min_ram_bytes,
        min_free_disk_bytes=1,
        min_cpu_threads=1,
        required_accelerators=("cpu",),
        supported_architectures=("arm64", "x86_64"),
    )
    reg.require_resource_profile(name, resource, s.sign("resource_profile", resource.digest))
    budget = RuntimeBudgetProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=release_epoch,
        max_peak_rss_delta_bytes=768 * MIB,
        max_wall_millis=20000,
        max_cpu_millis=20000,
    )
    reg.require_runtime_budget_profile(name, budget, s.sign("runtime_budget_profile", budget.digest))
    reg.require_cache_attestation(name)
    if state == "installed":
        reg.artifacts.install(descriptor, payload)
    elif state == "source":
        reg.register_artifact_source_bytes(
            descriptor,
            f"source:exp046:{name}",
            b"corrupt-independent-engine" if source_bad else payload,
        )
    elif state == "missing":
        pass
    else:
        raise ValueError(state)
    return impl, descriptor


def build_registry(
    root: str | os.PathLike[str],
    *,
    torch_state: str = "installed",
    c_state: str = "installed",
    torch_bad_source: bool = False,
    c_bad_source: bool = False,
    torch_trusted: bool = True,
    c_trusted: bool = True,
    torch_min_ram_bytes: int = 256 * MIB,
    c_min_ram_bytes: int = 256 * MIB,
):
    reg = CapabilityRegistry()
    reg.publisher_trust = trust_store()
    machine = os.uname().machine
    arch = "x86_64" if machine in {"x86_64", "amd64"} else "arm64"
    reg.set_device_profile(device(ram_gib=16, disk_gib=32, cpu_threads=8, architecture=arch))
    reg.require_resource_profiles_for_capability(CAPABILITY_ID)
    reg.require_runtime_budgets_for_capability(CAPABILITY_ID)
    reg.require_cache_attestation_for_capability(CAPABILITY_ID)
    reg.artifacts = PersistentArtifactStore(root, enable_cache_attestation=True)
    reg.artifact_acquirer = VerifiedArtifactAcquirer(reg.artifacts, reg.artifact_sources)
    reg.bundle_publications = BundlePublicationRegistry()

    torch_impl, torch_desc = _add_impl(
        reg,
        name=TORCH_ID,
        payload=torch_export_model_bytes(),
        loader_id=TORCH_LOADER,
        media_type="application/x-pytorch-exported-program",
        state=torch_state,
        source_bad=torch_bad_source,
        trusted=torch_trusted,
        min_ram_bytes=torch_min_ram_bytes,
    )
    c_impl, c_desc = _add_impl(
        reg,
        name=C_ID,
        payload=standalone_c_model_bytes(),
        loader_id=C_LOADER,
        media_type="application/vnd.vdnc.mlp-f32-v1",
        state=c_state,
        source_bad=c_bad_source,
        trusted=c_trusted,
        min_ram_bytes=c_min_ram_bytes,
    )
    return reg, {
        TORCH_ID: (torch_impl, torch_desc),
        C_ID: (c_impl, c_desc),
    }


def abstract_task(token_ids: list[int] | None = None) -> TaskProgram:
    token_ids = token_ids or [101, 7592, 2088, 102]
    return TaskProgram.from_dict({
        "goal": "execute one abstract neural capability across independent engine families",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": CAPABILITY_ID,
            "capability_contract": TRANSFORMER_PROBE_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS[CAPABILITY_ID].as_dict(),
            "input": {"token_ids": token_ids},
            "max_attempts": 1,
            "acceptance": [{"type": "non_empty"}],
        }],
    })


def explicit_task(reg: CapabilityRegistry, name: str, token_ids: list[int] | None = None) -> TaskProgram:
    token_ids = token_ids or [101, 7592, 2088, 102]
    return TaskProgram.from_dict({
        "goal": "execute a named independent native engine",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": name,
            "capability_contract": reg.contracts[name].as_dict(),
            "capability_manifest": reg.manifests[name].as_dict(),
            "implementation_manifests": [reg.implementation_manifests[name].as_dict()],
            "input": {"token_ids": token_ids},
            "max_attempts": 1,
            "acceptance": [{"type": "non_empty"}],
        }],
    })


__all__ = [
    "CAPABILITY_ID", "TORCH_ID", "C_ID", "TORCH_LOADER", "C_LOADER",
    "abstract_task", "build_registry", "expected_digest", "expected_values",
    "explicit_task", "standalone_c_model_bytes",
]
