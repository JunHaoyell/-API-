from __future__ import annotations

import hashlib
import io
import os
from functools import lru_cache
from pathlib import Path

from experiments.capability_resolver_fixture import signer, trust_store
from experiments.device_resource_fixture import GIB, device
from vdnc_vm.acquisition import VerifiedArtifactAcquirer
from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.bundles import BundlePublicationRegistry
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import TRANSFORMER_PROBE_CONTRACT
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import SignedManifestChain
from vdnc_vm.resource_profiles import ResourceProfile
from vdnc_vm.runtime_budgets import RuntimeBudgetProfile
from vdnc_vm.schema import TaskProgram

CAPABILITY_ID = "neural.transformer.probe"
LOADER_ID = "vdnc.torchscript-native-probe/v1"
MIB = 1024 * 1024


@lru_cache(maxsize=1)
def torchscript_model_bytes() -> bytes:
    """Build a deterministic tiny TorchScript MLP artifact.

    The artifact is a real TorchScript program executed by LibTorch.  We set all
    parameters explicitly so the model semantics do not depend on RNG state.
    """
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

    model = TinyNativeProbe().eval()
    example = torch.zeros((1, 4), dtype=torch.float32)
    scripted = torch.jit.trace(model, example)
    scripted = torch.jit.freeze(scripted)
    buffer = io.BytesIO()
    torch.jit.save(scripted, buffer)
    return buffer.getvalue()


def build_registry(
    root: str | os.PathLike[str], *, install: bool = True, source: bool = False,
    hardened: bool = True,
):
    reg = CapabilityRegistry()
    reg.publisher_trust = trust_store()
    reg.set_device_profile(device(ram_gib=16, disk_gib=32, cpu_threads=8, architecture="x86_64" if os.uname().machine == "x86_64" else "arm64"))
    reg.require_resource_profiles_for_capability(CAPABILITY_ID)
    reg.require_runtime_budgets_for_capability(CAPABILITY_ID)
    if hardened:
        reg.require_cache_attestation_for_capability(CAPABILITY_ID)
    else:
        # 042-style baseline: file-backed isolated worker with Python audit
        # confinement, but no kernel OS sandbox and no authenticated fast path.
        reg.require_confined_workers_for_capability(CAPABILITY_ID)
    reg.artifacts = PersistentArtifactStore(root, enable_cache_attestation=hardened)
    reg.artifact_acquirer = VerifiedArtifactAcquirer(reg.artifacts, reg.artifact_sources)
    reg.bundle_publications = BundlePublicationRegistry()

    payload = torchscript_model_bytes()
    descriptor = ArtifactDescriptor.from_bytes(
        "artifact:exp044:torchscript-native-probe",
        payload,
        role="model",
        media_type="application/x-pytorch-torchscript",
    )
    name = "neural.native.torchscript.reference"
    impl = reg.register_declared_artifact_bundle_implementation(
        name,
        artifacts=[descriptor],
        loader_id=LOADER_ID,
        contract=TRANSFORMER_PROBE_CONTRACT,
        capability_id=CAPABILITY_ID,
    )
    s = signer("trusted")
    reg.require_publisher_chain(name, SignedManifestChain(
        capability=s.sign("capability_manifest", reg.manifests[name].digest),
        implementation=s.sign("implementation_manifest", impl.digest),
    ))
    scope = "vdnc.reference/native-runtime/torchscript/stable"
    release = s.sign_release(
        release_scope=scope,
        implementation_id=name,
        release_epoch=1,
        capability_manifest_sha256=reg.manifests[name].digest,
        implementation_manifest_sha256=impl.digest,
    )
    reg.require_release_authorization(name, release, release_scope=scope)
    resource = ResourceProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=1,
        min_ram_bytes=512 * MIB,
        min_free_disk_bytes=1,
        min_cpu_threads=1,
        required_accelerators=("cpu",),
        supported_architectures=("arm64", "x86_64"),
    )
    reg.require_resource_profile(name, resource, s.sign("resource_profile", resource.digest))
    budget = RuntimeBudgetProfile(
        implementation_manifest_sha256=impl.digest,
        release_epoch=1,
        max_peak_rss_delta_bytes=768 * MIB,
        max_wall_millis=15000,
        max_cpu_millis=15000,
    )
    reg.require_runtime_budget_profile(name, budget, s.sign("runtime_budget_profile", budget.digest))
    if hardened:
        reg.require_cache_attestation(name)
    else:
        reg.require_confined_worker(name)
    if install:
        reg.artifacts.install(descriptor, payload)
    if source:
        reg.register_artifact_source_bytes(descriptor, "source:exp044:torchscript", payload)
    return reg, name, impl, descriptor, payload


def task(
    reg: CapabilityRegistry, name: str, token_ids: list[int] | None = None, *, instruction: str = "",
) -> TaskProgram:
    token_ids = token_ids or [101, 7592, 2088, 102]
    return TaskProgram.from_dict({
        "goal": "execute a real TorchScript/LibTorch model in the native sandbox",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": name,
            "instruction": instruction,
            "capability_contract": reg.contracts[name].as_dict(),
            "capability_manifest": reg.manifests[name].as_dict(),
            "implementation_manifests": [reg.implementation_manifests[name].as_dict()],
            "input": {"token_ids": token_ids},
            "max_attempts": 1,
            "acceptance": [{"type": "non_empty"}],
        }],
    })


def expected_digest(token_ids: list[int]) -> str:
    import struct
    import torch
    buf = io.BytesIO(torchscript_model_bytes())
    model = torch.jit.load(buf, map_location="cpu").eval()
    x = torch.tensor([[float(v) / 65535.0 for v in token_ids]], dtype=torch.float32)
    with torch.inference_mode():
        out = model(x)[0].to(dtype=torch.float32).tolist()
    return "sha256:" + hashlib.sha256(struct.pack("<2f", *[float(v) for v in out])).hexdigest()


__all__ = [
    "CAPABILITY_ID", "LOADER_ID", "build_registry", "expected_digest", "task",
    "torchscript_model_bytes",
]
