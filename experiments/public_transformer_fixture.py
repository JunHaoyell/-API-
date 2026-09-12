from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Mapping

from vdnc_vm.artifacts import ArtifactDescriptor, BertTinySafetensorsProbeLoader
from vdnc_vm.bundles import PersistentBundlePublicationStore
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.contracts import TRANSFORMER_PROBE_CONTRACT
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import PublisherSigner, PublisherTrustStore, SignedManifestChain
from vdnc_vm.release_freshness import PersistentReleaseFreshnessStore
from vdnc_vm.schema import TaskProgram

IMPLEMENTATION_ID = "neural.transformer.bert-tiny-public"
CAPABILITY_ID = "neural.transformer.probe"
RELEASE_SCOPE = "vdnc.reference/transformer/bert-tiny-public/stable"
PUBLISHER_ID = "publisher.vdnc.reference"
KEY_ID = "reference-2026a"
RELEASE_EPOCH = 1

# Public model integration target. The digest and exact size are pinned from the
# public repository's safetensors/Xet metadata; URL/location is not a trust root.
PUBLIC_MODEL_URL = "https://huggingface.co/gtvfrog/BERT-Tiny/resolve/685ea533f744e3f2ab19c7437721ad10e0dcbd45/model.safetensors"
PUBLIC_MODEL_SHA256 = "sha256:b391e2516fa40bbc82ed240b30d3f418b7c5a73cda4a336793f5faac9007736c"
PUBLIC_MODEL_BYTES = 17_547_912


def public_model_descriptor() -> ArtifactDescriptor:
    return ArtifactDescriptor(
        artifact_id="artifact:exp036:bert-tiny-model",
        role="model",
        media_type="application/x-safetensors",
        sha256=PUBLIC_MODEL_SHA256,
        size_bytes=PUBLIC_MODEL_BYTES,
    )


def reference_signer() -> PublisherSigner:
    seed = hashlib.sha256(b"vdnc-exp036-reference-integration-publisher").digest()
    return PublisherSigner.from_seed(PUBLISHER_ID, KEY_ID, seed)


def build_registry(
    cache_root: str | Path,
    *,
    source_url: str | None = None,
    descriptor_override: ArtifactDescriptor | None = None,
):
    store = PersistentArtifactStore(cache_root)
    bundles = PersistentBundlePublicationStore(cache_root)
    registry = CapabilityRegistry(artifacts=store, bundle_publications=bundles)
    sources = HttpArtifactSourceRegistry(read_size=256 * 1024, timeout=60.0)
    base = VerifiedHttpArtifactAcquirer(store, sources)
    coordinated = CoordinatedArtifactAcquirer(base, FileAcquisitionCoordinator(cache_root))
    registry.artifact_sources = sources
    registry.artifact_acquirer = coordinated
    registry.release_freshness = PersistentReleaseFreshnessStore(cache_root)

    descriptor = descriptor_override or public_model_descriptor()
    implementation = registry.register_declared_artifact_bundle_implementation(
        IMPLEMENTATION_ID,
        artifacts=[descriptor],
        loader_id="vdnc.bert-tiny-safetensors-probe/v1",
        contract=TRANSFORMER_PROBE_CONTRACT,
        capability_id=CAPABILITY_ID,
    )

    signer = reference_signer()
    trust = PublisherTrustStore()
    trust.trust_key(signer.publisher_id, signer.key_id, signer.public_key_bytes)
    registry.publisher_trust = trust
    chain = SignedManifestChain(
        capability=signer.sign(
            "capability_manifest", registry.manifests[IMPLEMENTATION_ID].digest
        ),
        implementation=signer.sign("implementation_manifest", implementation.digest),
    )
    registry.require_publisher_chain(IMPLEMENTATION_ID, chain)
    release = signer.sign_release(
        release_scope=RELEASE_SCOPE,
        implementation_id=IMPLEMENTATION_ID,
        release_epoch=RELEASE_EPOCH,
        capability_manifest_sha256=registry.manifests[IMPLEMENTATION_ID].digest,
        implementation_manifest_sha256=implementation.digest,
    )
    registry.require_release_authorization(
        IMPLEMENTATION_ID, release, release_scope=RELEASE_SCOPE
    )

    if source_url:
        source_id = "http:" + descriptor.artifact_id
        sources.register_url(source_id, source_url)
        coordinated.bind(descriptor, source_id)

    loader = registry.artifact_loaders.loaders["vdnc.bert-tiny-safetensors-probe/v1"]
    assert isinstance(loader, BertTinySafetensorsProbeLoader)
    return registry, implementation, sources, base, coordinated, loader


def task(implementation, token_ids: list[int]) -> TaskProgram:
    return TaskProgram.from_dict(
        {
            "goal": "execute a public pretrained BERT-Tiny Transformer probe",
            "final_step": "probe",
            "steps": [
                {
                    "id": "probe",
                    "capability": IMPLEMENTATION_ID,
                    "capability_contract": TRANSFORMER_PROBE_CONTRACT.as_dict(),
                    "capability_manifest": BUILTIN_MANIFESTS[CAPABILITY_ID].as_dict(),
                    "implementation_manifests": [implementation.as_dict()],
                    "input": {"token_ids": token_ids},
                    "max_attempts": 1,
                    "acceptance": [{"type": "non_empty"}],
                }
            ],
        }
    )
