from __future__ import annotations

import hashlib
import io
import os
import struct
from functools import lru_cache
from pathlib import Path

from experiments.capability_resolver_fixture import signer, trust_store
from experiments.device_resource_fixture import device
from experiments.native_runtime_fixture import torchscript_model_bytes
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
TORCHSCRIPT_ID = "neural.native.a.torchscript"
EXPORT_ID = "neural.native.b.torch-export"
TORCHSCRIPT_LOADER = "vdnc.torchscript-native-probe/v1"
EXPORT_LOADER = "vdnc.torch-export-native-probe/v1"
MIB = 1024 * 1024


def _model():
    import torch

    class TinyNativeProbe(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.fc1 = torch.nn.Linear(4, 6)
            self.fc2 = torch.nn.Linear(6, 2)
            with torch.no_grad():
                self.fc1.weight.copy_(torch.tensor([
                    [0.20, -0.10, 0.30, 0.05],
                    [-0.40, 0.15, 0.10, 0.25],
                    [0.05, 0.35, -0.20, 0.10],
                    [0.30, 0.20, 0.10, -0.25],
                    [-0.15, 0.05, 0.40, 0.30],
                    [0.25, -0.30, 0.15, 0.20],
                ], dtype=torch.float32))
                self.fc1.bias.copy_(torch.tensor([0.01, -0.02, 0.03, 0.00, -0.01, 0.02]))
                self.fc2.weight.copy_(torch.tensor([
                    [0.50, -0.25, 0.10, 0.30, -0.20, 0.15],
                    [-0.20, 0.35, 0.25, -0.10, 0.40, -0.30],
                ], dtype=torch.float32))
                self.fc2.bias.copy_(torch.tensor([0.05, -0.05]))

        def forward(self, x):
            return self.fc2(torch.tanh(self.fc1(x)))

    return TinyNativeProbe().eval()


@lru_cache(maxsize=1)
def torch_export_model_bytes() -> bytes:
    import torch
    exported = torch.export.export(_model(), (torch.zeros((1, 4), dtype=torch.float32),))
    buf = io.BytesIO()
    torch.export.save(exported, buf)
    return buf.getvalue()


def canonical_expected_digest(token_ids: list[int]) -> str:
    import torch
    x = torch.tensor([[float(v) / 65535.0 for v in token_ids]], dtype=torch.float32)
    with torch.inference_mode():
        values = [float(v) for v in _model()(x)[0].to(dtype=torch.float32).tolist()]
    return "sha256:" + hashlib.sha256(struct.pack("<2f", *values)).hexdigest()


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
):
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp045:{name}", payload, role="model", media_type=media_type,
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
    scope = f"vdnc.reference/native-backend-equivalence/{name}/stable"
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
        min_ram_bytes=512 * MIB,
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
            descriptor, f"source:exp045:{name}", b"bad-native-backend" if source_bad else payload,
        )
    elif state == "missing":
        pass
    else:
        raise ValueError(state)
    return impl, descriptor


def build_registry(
    root: str | os.PathLike[str],
    *,
    torchscript_state: str = "installed",
    export_state: str = "installed",
    torchscript_bad_source: bool = False,
    export_bad_source: bool = False,
    export_trusted: bool = True,
):
    reg = CapabilityRegistry()
    reg.publisher_trust = trust_store()
    arch = "x86_64" if os.uname().machine == "x86_64" else "arm64"
    reg.set_device_profile(device(ram_gib=16, disk_gib=32, cpu_threads=8, architecture=arch))
    reg.require_resource_profiles_for_capability(CAPABILITY_ID)
    reg.require_runtime_budgets_for_capability(CAPABILITY_ID)
    reg.require_cache_attestation_for_capability(CAPABILITY_ID)
    reg.artifacts = PersistentArtifactStore(root, enable_cache_attestation=True)
    reg.artifact_acquirer = VerifiedArtifactAcquirer(reg.artifacts, reg.artifact_sources)
    reg.bundle_publications = BundlePublicationRegistry()

    ts_impl, ts_desc = _add_impl(
        reg, name=TORCHSCRIPT_ID, payload=torchscript_model_bytes(),
        loader_id=TORCHSCRIPT_LOADER, media_type="application/x-pytorch-torchscript",
        state=torchscript_state, source_bad=torchscript_bad_source,
    )
    ex_impl, ex_desc = _add_impl(
        reg, name=EXPORT_ID, payload=torch_export_model_bytes(),
        loader_id=EXPORT_LOADER, media_type="application/x-pytorch-exported-program",
        state=export_state, source_bad=export_bad_source, trusted=export_trusted,
    )
    return reg, {
        TORCHSCRIPT_ID: (ts_impl, ts_desc),
        EXPORT_ID: (ex_impl, ex_desc),
    }


def abstract_task(token_ids: list[int] | None = None) -> TaskProgram:
    token_ids = token_ids or [101, 7592, 2088, 102]
    return TaskProgram.from_dict({
        "goal": "execute an abstract native neural probe without naming a backend",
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
        "goal": "execute a named native backend",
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
    "CAPABILITY_ID", "TORCHSCRIPT_ID", "EXPORT_ID", "TORCHSCRIPT_LOADER", "EXPORT_LOADER",
    "abstract_task", "build_registry", "canonical_expected_digest", "explicit_task",
    "torch_export_model_bytes",
]
