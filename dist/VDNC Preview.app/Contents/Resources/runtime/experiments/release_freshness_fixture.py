from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from experiments.publisher_identity_fixture import (
    bundle_parts,
    chain_for,
    register_candidate,
    signers,
    task,
    trust_for,
)
from vdnc_vm.acquisition import ArtifactSourceRegistry, VerifiedArtifactAcquirer
from vdnc_vm.bundles import PersistentBundlePublicationStore
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.publisher_trust import SignedReleaseEnvelope
from vdnc_vm.release_freshness import PersistentReleaseFreshnessStore, ReleaseFreshnessStore

RELEASE_SCOPE = "publisher.alpha/tool.math/candidate/stable"


def release_for(
    reg: CapabilityRegistry,
    impl,
    *,
    epoch: int,
    signer: str = "alpha-old",
    release_scope: str = RELEASE_SCOPE,
    implementation_digest: str | None = None,
) -> SignedReleaseEnvelope:
    cap_digest = reg.manifests[impl.implementation_id].digest
    return signers()[signer].sign_release(
        release_scope=release_scope,
        implementation_id=impl.implementation_id,
        release_epoch=epoch,
        capability_manifest_sha256=cap_digest,
        implementation_manifest_sha256=implementation_digest or impl.digest,
    )


def attach_release(
    reg: CapabilityRegistry,
    impl,
    *,
    epoch: int,
    signer: str = "alpha-old",
    trust_labels: tuple[str, ...] = ("alpha-old",),
    release_scope: str = RELEASE_SCOPE,
    freshness=None,
):
    reg.publisher_trust = trust_for(*trust_labels)
    chain = chain_for(
        reg,
        impl,
        capability_signer=signer,
        implementation_signer=signer,
    )
    reg.require_publisher_chain(impl.implementation_id, chain)
    release = release_for(
        reg, impl, epoch=epoch, signer=signer, release_scope=release_scope
    )
    reg.require_release_authorization(
        impl.implementation_id, release, release_scope=release_scope
    )
    if freshness is not None:
        reg.release_freshness = freshness
    return release


def make_release_registry(
    tag: str,
    epoch: int,
    *,
    signer: str = "alpha-old",
    trust_labels: tuple[str, ...] | None = None,
    freshness=None,
):
    reg = CapabilityRegistry()
    impl = register_candidate(reg, "candidate", tag)
    labels = trust_labels or tuple(dict.fromkeys((signer,)))
    release = attach_release(
        reg,
        impl,
        epoch=epoch,
        signer=signer,
        trust_labels=labels,
        freshness=freshness,
    )
    return reg, impl, release


def payloads_for(tag: str) -> dict[str, bytes]:
    return {artifact_id: payload for artifact_id, payload, _, _ in bundle_parts("candidate", tag)}


def wire_persistent(
    reg: CapabilityRegistry,
    impl,
    root: str | Path,
    *,
    tag: str,
    install_all: bool = True,
    broken_artifact_id: str | None = None,
    bundle_crash_hook=None,
):
    store = PersistentArtifactStore(root)
    sources = ArtifactSourceRegistry()
    acquirer = VerifiedArtifactAcquirer(store, sources)
    payloads = payloads_for(tag)
    for descriptor in impl.artifacts:
        payload = payloads[descriptor.artifact_id]
        if install_all and descriptor.artifact_id != broken_artifact_id:
            try:
                store.snapshot(descriptor)
            except Exception:
                store.install(descriptor, payload)
        elif descriptor.artifact_id == broken_artifact_id:
            source_id = "broken:" + descriptor.artifact_id
            def broken(data=payload):
                yield data[: max(1, len(data) // 2)]
                raise RuntimeError("interrupted")
            sources.register(source_id, broken)
            acquirer.bind(descriptor, source_id)
        else:
            source_id = "source:" + descriptor.artifact_id
            sources.register_bytes(source_id, payload, chunk_size=5)
            acquirer.bind(descriptor, source_id)
    reg.artifacts = store
    reg.artifact_sources = sources
    reg.artifact_acquirer = acquirer
    reg.bundle_publications = PersistentBundlePublicationStore(root, crash_hook=bundle_crash_hook)
    reg.release_freshness = PersistentReleaseFreshnessStore(root)
    return store, acquirer


def mutated_epoch(envelope: SignedReleaseEnvelope, epoch: int) -> SignedReleaseEnvelope:
    return replace(envelope, release_epoch=epoch)
