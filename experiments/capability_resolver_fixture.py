from __future__ import annotations

import hashlib
import json

from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import TRANSFORMER_TEXT_PROBE_CONTRACT, SENTIMENT_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.publisher_trust import PublisherSigner, PublisherTrustStore, SignedManifestChain
from vdnc_vm.schema import TaskProgram

CAPABILITY_ID = "neural.transformer.text-probe"
PUBLISHER_ID = "publisher.vdnc.resolver"
KEY_ID = "resolver-2026a"


def signer(label: str = "trusted") -> PublisherSigner:
    seed = hashlib.sha256(("vdnc-exp038:" + label).encode()).digest()
    publisher = PUBLISHER_ID if label == "trusted" else f"publisher.vdnc.{label}"
    key = KEY_ID if label == "trusted" else f"{label}-2026a"
    return PublisherSigner.from_seed(publisher, key, seed)


def trust_store() -> PublisherTrustStore:
    trust = PublisherTrustStore()
    s = signer("trusted")
    trust.trust_key(s.publisher_id, s.key_id, s.public_key_bytes)
    return trust


def program_payload(tag: str) -> bytes:
    digest = "sha256:" + hashlib.sha256(tag.encode()).hexdigest()
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": digest},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def add_candidate(
    reg: CapabilityRegistry,
    name: str,
    *,
    tag: str | None = None,
    installed: bool = False,
    source: bool = False,
    bad_source: bool = False,
    trusted: bool = True,
    release_epoch: int = 1,
    contract=TRANSFORMER_TEXT_PROBE_CONTRACT,
):
    tag = tag or name
    payload = program_payload(tag)
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp038:{name}",
        payload,
        role="program",
        media_type="application/vnd.vdnc.executable+json",
    )
    impl = reg.register_declared_artifact_bundle_implementation(
        name,
        artifacts=[descriptor],
        loader_id="vdnc.json-output/v1",
        contract=contract,
        capability_id=CAPABILITY_ID,
    )
    s = signer("trusted" if trusted else "untrusted")
    chain = SignedManifestChain(
        capability=s.sign("capability_manifest", reg.manifests[name].digest),
        implementation=s.sign("implementation_manifest", impl.digest),
    )
    reg.require_publisher_chain(name, chain)
    scope = f"vdnc.reference/resolver/{name}/stable"
    release = s.sign_release(
        release_scope=scope,
        implementation_id=name,
        release_epoch=release_epoch,
        capability_manifest_sha256=reg.manifests[name].digest,
        implementation_manifest_sha256=impl.digest,
    )
    reg.require_release_authorization(name, release, release_scope=scope)
    if installed:
        reg.artifacts.install(descriptor, payload)
    if source:
        reg.register_artifact_source_bytes(
            descriptor,
            "source:" + name,
            b"wrong-bytes" if bad_source else payload,
        )
    return impl, descriptor, payload, release


def build_registry() -> CapabilityRegistry:
    reg = CapabilityRegistry()
    reg.publisher_trust = trust_store()
    return reg


def abstract_task(text: str = "hello world") -> TaskProgram:
    return TaskProgram.from_dict(
        {
            "goal": "resolve an abstract neural capability without naming a model implementation",
            "final_step": "probe",
            "steps": [
                {
                    "id": "probe",
                    "capability": CAPABILITY_ID,
                    "capability_contract": TRANSFORMER_TEXT_PROBE_CONTRACT.as_dict(),
                    "capability_manifest": BUILTIN_MANIFESTS[CAPABILITY_ID].as_dict(),
                    "input": {"text": text},
                    "max_attempts": 1,
                    "acceptance": [{"type": "non_empty"}],
                }
            ],
        }
    )


def wrong_contract():
    return SENTIMENT_CONTRACT
