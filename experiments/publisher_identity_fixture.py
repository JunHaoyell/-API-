from __future__ import annotations

import hashlib
import json
from dataclasses import replace

from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.publisher_trust import (
    PublisherSigner,
    PublisherTrustStore,
    SignedDigestEnvelope,
    SignedManifestChain,
)
from vdnc_vm.schema import TaskProgram


def _seed(label: str) -> bytes:
    return hashlib.sha256(("vdnc-exp033:" + label).encode("utf-8")).digest()


def signers() -> dict[str, PublisherSigner]:
    return {
        "alpha-old": PublisherSigner.from_seed("publisher.alpha", "alpha-2026a", _seed("alpha-old")),
        "alpha-new": PublisherSigner.from_seed("publisher.alpha", "alpha-2026b", _seed("alpha-new")),
        "beta": PublisherSigner.from_seed("publisher.beta", "beta-2026a", _seed("beta")),
        "unknown": PublisherSigner.from_seed("publisher.unknown", "unknown-2026a", _seed("unknown")),
    }


def program_payload(output: str = "2") -> bytes:
    return json.dumps(
        {"program_version": "vdnc.bundle-json/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def bundle_parts(name: str, tag: str = "v1", output: str = "2") -> list[tuple[str, bytes, str, str]]:
    prefix = f"artifact:{name}"
    return [
        (f"{prefix}:01-program", program_payload(output), "program", "application/vnd.vdnc.bundle+json"),
        (f"{prefix}:02-tokenizer", f"tokenizer:{tag}".encode(), "tokenizer", "application/json"),
        (f"{prefix}:03-config", f"config:{tag}".encode(), "config", "application/json"),
    ]


def register_candidate(reg: CapabilityRegistry, name: str = "candidate", tag: str = "v1", output: str = "2"):
    return reg.register_artifact_bundle_implementation(
        name,
        artifacts=bundle_parts(name, tag, output),
        loader_id="vdnc.bundle-json/v1",
        contract=MATH_CONTRACT,
        capability_id="tool.math",
    )


def build_registry(name: str = "candidate", tag: str = "v1", output: str = "2"):
    reg = CapabilityRegistry()
    impl = register_candidate(reg, name, tag, output)
    return reg, impl


def trust_for(*labels: str) -> PublisherTrustStore:
    all_signers = signers()
    trust = PublisherTrustStore()
    for label in labels:
        signer = all_signers[label]
        trust.trust_key(signer.publisher_id, signer.key_id, signer.public_key_bytes)
    return trust


def chain_for(
    reg: CapabilityRegistry,
    impl,
    *,
    capability_signer: str = "alpha-old",
    implementation_signer: str = "alpha-old",
    capability_digest: str | None = None,
    implementation_digest: str | None = None,
    capability_type: str = "capability_manifest",
    implementation_type: str = "implementation_manifest",
) -> SignedManifestChain:
    ss = signers()
    cap = ss[capability_signer].sign(
        capability_type,
        capability_digest or reg.manifests[impl.implementation_id].digest,
    )
    implementation = ss[implementation_signer].sign(
        implementation_type,
        implementation_digest or impl.digest,
    )
    return SignedManifestChain(capability=cap, implementation=implementation)


def forged(envelope: SignedDigestEnvelope) -> SignedDigestEnvelope:
    import base64
    raw = bytearray(base64.b64decode(envelope.signature_b64))
    raw[0] ^= 0x01
    return replace(envelope, signature_b64=base64.b64encode(bytes(raw)).decode("ascii"))


def attach(
    reg: CapabilityRegistry,
    impl,
    chain: SignedManifestChain,
    trust: PublisherTrustStore,
) -> None:
    reg.publisher_trust = trust
    reg.require_publisher_chain(impl.implementation_id, chain)


def task(primary_impl, *, fallback_impls=()):
    impls = (primary_impl, *fallback_impls)
    fallbacks = [item.implementation_id for item in fallback_impls]
    # All implementations are registered against the same abstract manifest.
    reg = CapabilityRegistry()
    reference = register_candidate(reg, "reference", "reference")
    cap_manifest = reg.manifests["reference"]
    return TaskProgram.from_dict(
        {
            "goal": "publisher identity",
            "final_step": "probe",
            "steps": [
                {
                    "id": "probe",
                    "capability": primary_impl.implementation_id,
                    "fallback_capabilities": fallbacks,
                    "capability_contract": MATH_CONTRACT.as_dict(),
                    "capability_manifest": cap_manifest.as_dict(),
                    "implementation_manifests": [item.as_dict() for item in impls],
                    "input": {"expression": "1+1"},
                    "max_attempts": 1,
                    "acceptance": [{"type": "equals", "value": "2"}],
                }
            ],
        }
    )
