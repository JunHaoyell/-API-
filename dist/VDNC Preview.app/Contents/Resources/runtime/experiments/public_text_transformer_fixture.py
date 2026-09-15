from __future__ import annotations

import hashlib
from pathlib import Path

from vdnc_vm.artifacts import ArtifactDescriptor, BertTinyWordPieceTextProbeLoader
from vdnc_vm.bundles import PersistentBundlePublicationStore
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.contracts import TRANSFORMER_TEXT_PROBE_CONTRACT
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import PublisherSigner, PublisherTrustStore, SignedManifestChain
from vdnc_vm.release_freshness import PersistentReleaseFreshnessStore
from vdnc_vm.schema import TaskProgram

from experiments.public_transformer_fixture import (
    PUBLIC_MODEL_BYTES,
    PUBLIC_MODEL_SHA256,
    PUBLIC_MODEL_URL,
    public_model_descriptor,
)

IMPLEMENTATION_ID = "neural.transformer.bert-tiny-public-text"
CAPABILITY_ID = "neural.transformer.text-probe"
RELEASE_SCOPE = "vdnc.reference/transformer/bert-tiny-public-text/stable"
PUBLISHER_ID = "publisher.vdnc.reference"
KEY_ID = "reference-2026a"
RELEASE_EPOCH = 1

# Standard BERT uncased WordPiece vocabulary used by bert-tiny. The digest is
# pinned independently of the source URL. The source may be replaced by any
# mirror serving exactly these bytes without changing execution authority.
PUBLIC_VOCAB_URL = "https://s3.amazonaws.com/models.huggingface.co/bert/bert-base-uncased-vocab.txt"
PUBLIC_VOCAB_SHA256 = "sha256:07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3"
PUBLIC_VOCAB_BYTES = 231_508


def public_vocab_descriptor() -> ArtifactDescriptor:
    return ArtifactDescriptor(
        artifact_id="artifact:exp037:bert-uncased-vocab",
        role="tokenizer",
        media_type="text/plain; charset=utf-8",
        sha256=PUBLIC_VOCAB_SHA256,
        size_bytes=PUBLIC_VOCAB_BYTES,
    )


def reference_signer() -> PublisherSigner:
    seed = hashlib.sha256(b"vdnc-exp037-reference-integration-publisher").digest()
    return PublisherSigner.from_seed(PUBLISHER_ID, KEY_ID, seed)


def build_registry(
    cache_root: str | Path,
    *,
    model_source_url: str | None = None,
    vocab_source_url: str | None = None,
    model_descriptor_override: ArtifactDescriptor | None = None,
    vocab_descriptor_override: ArtifactDescriptor | None = None,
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

    model = model_descriptor_override or public_model_descriptor()
    vocab = vocab_descriptor_override or public_vocab_descriptor()
    implementation = registry.register_declared_artifact_bundle_implementation(
        IMPLEMENTATION_ID,
        artifacts=[model, vocab],
        loader_id="vdnc.bert-tiny-wordpiece-text-probe/v1",
        contract=TRANSFORMER_TEXT_PROBE_CONTRACT,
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

    if model_source_url:
        source_id = "http:" + model.artifact_id
        sources.register_url(source_id, model_source_url)
        coordinated.bind(model, source_id)
    if vocab_source_url:
        source_id = "http:" + vocab.artifact_id
        sources.register_url(source_id, vocab_source_url)
        coordinated.bind(vocab, source_id)

    loader = registry.artifact_loaders.loaders["vdnc.bert-tiny-wordpiece-text-probe/v1"]
    assert isinstance(loader, BertTinyWordPieceTextProbeLoader)
    return registry, implementation, sources, base, coordinated, loader


def task(implementation, text: str) -> TaskProgram:
    return TaskProgram.from_dict(
        {
            "goal": "tokenize natural language and execute a public pretrained BERT-Tiny probe",
            "final_step": "probe",
            "steps": [
                {
                    "id": "probe",
                    "capability": IMPLEMENTATION_ID,
                    "capability_contract": TRANSFORMER_TEXT_PROBE_CONTRACT.as_dict(),
                    "capability_manifest": BUILTIN_MANIFESTS[CAPABILITY_ID].as_dict(),
                    "implementation_manifests": [implementation.as_dict()],
                    "input": {"text": text},
                    "max_attempts": 1,
                    "acceptance": [{"type": "non_empty"}],
                }
            ],
        }
    )
