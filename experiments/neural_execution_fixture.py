from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Mapping

from vdnc_vm.artifacts import ArtifactDescriptor, MLPTextClassifierLoader
from vdnc_vm.bundles import PersistentBundlePublicationStore
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.contracts import SENTIMENT_CONTRACT
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import PublisherSigner, PublisherTrustStore, SignedManifestChain
from vdnc_vm.release_freshness import PersistentReleaseFreshnessStore
from vdnc_vm.schema import TaskProgram

ASSET_ROOT = Path(__file__).resolve().parents[1] / "models" / "experiment-035"
IMPLEMENTATION_ID = "neural.sentiment.tiny-mlp"
CAPABILITY_ID = "neural.sentiment.classify"
RELEASE_SCOPE = "vdnc.reference/sentiment/tiny-mlp/stable"
PUBLISHER_ID = "publisher.vdnc.reference"
KEY_ID = "reference-2026a"
RELEASE_EPOCH = 1


def asset_payloads() -> dict[str, bytes]:
    return {
        "artifact:exp035:model": (ASSET_ROOT / "tiny-sentiment-mlp.json").read_bytes(),
        "artifact:exp035:tokenizer": (ASSET_ROOT / "tiny-sentiment-tokenizer.json").read_bytes(),
    }


def descriptors() -> tuple[ArtifactDescriptor, ArtifactDescriptor]:
    payloads = asset_payloads()
    model = ArtifactDescriptor.from_bytes(
        "artifact:exp035:model",
        payloads["artifact:exp035:model"],
        role="model",
        media_type="application/vnd.vdnc.neural.mlp+json",
    )
    tokenizer = ArtifactDescriptor.from_bytes(
        "artifact:exp035:tokenizer",
        payloads["artifact:exp035:tokenizer"],
        role="tokenizer",
        media_type="application/vnd.vdnc.tokenizer+json",
    )
    return model, tokenizer


def frozen_eval() -> list[tuple[str, str]]:
    raw = json.loads((ASSET_ROOT / "training-data.json").read_text("utf-8"))
    return [(item["text"], item["label"]) for item in raw["frozen_eval"]]


def reference_signer() -> PublisherSigner:
    seed = hashlib.sha256(b"vdnc-exp035-reference-publisher").digest()
    return PublisherSigner.from_seed(PUBLISHER_ID, KEY_ID, seed)


def build_registry(
    cache_root: str | Path,
    *,
    source_urls: Mapping[str, str] | None = None,
    payload_override: Mapping[str, bytes] | None = None,
):
    store = PersistentArtifactStore(cache_root)
    bundles = PersistentBundlePublicationStore(cache_root)
    registry = CapabilityRegistry(artifacts=store, bundle_publications=bundles)
    sources = HttpArtifactSourceRegistry(read_size=1024)
    base = VerifiedHttpArtifactAcquirer(store, sources)
    coordinated = CoordinatedArtifactAcquirer(base, FileAcquisitionCoordinator(cache_root))
    registry.artifact_sources = sources
    registry.artifact_acquirer = coordinated
    registry.release_freshness = PersistentReleaseFreshnessStore(cache_root)

    model_desc, tokenizer_desc = descriptors()
    if payload_override:
        # Used only by adversarial/unit fixtures: recalculate the exact descriptor
        # for intentionally different signed content rather than pretending old
        # hashes still authorize new bytes.
        base_payloads = asset_payloads()
        merged = {**base_payloads, **dict(payload_override)}
        model_desc = ArtifactDescriptor.from_bytes(
            model_desc.artifact_id,
            merged[model_desc.artifact_id],
            role="model",
            media_type=model_desc.media_type,
        )
        tokenizer_desc = ArtifactDescriptor.from_bytes(
            tokenizer_desc.artifact_id,
            merged[tokenizer_desc.artifact_id],
            role="tokenizer",
            media_type=tokenizer_desc.media_type,
        )

    implementation = registry.register_declared_artifact_bundle_implementation(
        IMPLEMENTATION_ID,
        artifacts=[model_desc, tokenizer_desc],
        loader_id="vdnc.mlp-text-classifier/v1",
        contract=SENTIMENT_CONTRACT,
        capability_id=CAPABILITY_ID,
    )

    signer = reference_signer()
    trust = PublisherTrustStore()
    trust.trust_key(signer.publisher_id, signer.key_id, signer.public_key_bytes)
    registry.publisher_trust = trust
    chain = SignedManifestChain(
        capability=signer.sign("capability_manifest", registry.manifests[IMPLEMENTATION_ID].digest),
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

    if source_urls:
        by_id = {item.artifact_id: item for item in implementation.artifacts}
        for artifact_id, url in source_urls.items():
            descriptor = by_id[artifact_id]
            source_id = "http:" + artifact_id
            sources.register_url(source_id, url)
            coordinated.bind(descriptor, source_id)

    loader = registry.artifact_loaders.loaders["vdnc.mlp-text-classifier/v1"]
    assert isinstance(loader, MLPTextClassifierLoader)
    return registry, implementation, sources, base, coordinated, loader


def task(implementation, text: str, expected: str) -> TaskProgram:
    return TaskProgram.from_dict(
        {
            "goal": "real neural sentiment classification",
            "final_step": "classify",
            "steps": [
                {
                    "id": "classify",
                    "capability": IMPLEMENTATION_ID,
                    "capability_contract": SENTIMENT_CONTRACT.as_dict(),
                    "capability_manifest": BUILTIN_MANIFESTS[CAPABILITY_ID].as_dict(),
                    "implementation_manifests": [implementation.as_dict()],
                    "input": {"text": text},
                    "max_attempts": 1,
                    "acceptance": [{"type": "equals", "value": expected}],
                }
            ],
        }
    )
