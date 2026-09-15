from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from experiments.cross_platform_capability_fixture import NONCE, candidate, portable_request, vm
from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowVM
from vdnc_vm.contracts import CapabilityContract
from vdnc_vm.publisher_trust import PublisherSigner, PublisherTrustStore, SignedManifestChain
from vdnc_vm.unified_capability import (
    ManagedSemanticAuthorization,
    ManagedSemanticEvidence,
    UnifiedCapabilityContract,
    UnifiedCapabilityHost,
    UnifiedCapabilitySpec,
)


PUBLISHER_ID = "publisher.vdnc.unified"
KEY_ID = "unified-2026a"
OUTPUT_SCHEMA = "vdnc.unified-object/v1"
MANAGED_CONTRACT = CapabilityContract(
    input_schema="vdnc.text-step/v1",
    output_schema=OUTPUT_SCHEMA,
    verifier_profile="vdnc.acceptance/v1",
)


def _signer() -> PublisherSigner:
    return PublisherSigner.from_seed(
        PUBLISHER_ID,
        KEY_ID,
        hashlib.sha256(b"vdnc-experiment-056-unified-publisher").digest(),
    )


def build_registry() -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.schemas.register(OUTPUT_SCHEMA, {"type": "object"})
    signer = _signer()
    trust = PublisherTrustStore()
    trust.trust_key(signer.publisher_id, signer.key_id, signer.public_key_bytes)
    registry.publisher_trust = trust
    return registry


def add_managed_candidate(
    registry: CapabilityRegistry,
    name: str,
    *,
    output: Mapping[str, Any] | None = None,
    installed: bool = False,
    source: bool = False,
    bad_source: bool = False,
    trusted: bool = True,
) -> ManagedSemanticAuthorization:
    value = dict(output or {"value": 7})
    payload = json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": value},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    descriptor = ArtifactDescriptor.from_bytes(
        f"artifact:exp056:{name}",
        payload,
        role="program",
        media_type="application/vnd.vdnc.executable+json",
    )
    implementation = registry.register_declared_artifact_bundle_implementation(
        name,
        artifacts=[descriptor],
        loader_id="vdnc.json-output/v1",
        contract=MANAGED_CONTRACT,
        capability_id=portable_request().contract.capability_id,
    )
    signer = _signer() if trusted else PublisherSigner.from_seed(
        "publisher.vdnc.untrusted",
        "untrusted-2026a",
        hashlib.sha256(b"vdnc-experiment-056-untrusted").digest(),
    )
    registry.require_publisher_chain(
        name,
        SignedManifestChain(
            capability=signer.sign("capability_manifest", registry.manifests[name].digest),
            implementation=signer.sign("implementation_manifest", implementation.digest),
        ),
    )
    scope = f"vdnc.reference/unified/{name}/stable"
    release = signer.sign_release(
        release_scope=scope,
        implementation_id=name,
        release_epoch=1,
        capability_manifest_sha256=registry.manifests[name].digest,
        implementation_manifest_sha256=implementation.digest,
    )
    registry.require_release_authorization(name, release, release_scope=scope)
    evidence = ManagedSemanticEvidence(
        semantic_profile_id=portable_request().semantic_profile_id,
        capability_manifest_sha256=registry.manifests[name].digest,
        implementation_manifest_sha256=implementation.digest,
        executed=True,
        passed=True,
        checks={"structured_output": True, "semantic_invariant": True},
    )
    authorization = ManagedSemanticAuthorization(
        evidence=evidence,
        signature=signer.sign("managed_semantic_evidence", evidence.digest),
    )
    if installed:
        registry.artifacts.install(descriptor, payload)
    if source:
        registry.register_artifact_source_bytes(
            descriptor,
            "source:" + name,
            b"tampered-artifact" if bad_source else payload,
        )
    return authorization


def unified_program(contract: UnifiedCapabilityContract) -> CapabilityDataflowProgram:
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.2",
        "slots": [{
            "name": "generator",
            "capability_id": contract.capability_id,
            "contract_digest": contract.digest,
            "semantic_profile_id": contract.semantic_profile_id,
        }],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "generator", "dst": "%lease"}},
            {"op": "cap.invoke", "args": {
                "lease": "%lease",
                "dst": "%raw",
                "request": {"payload": {
                    "prompt": "Return the verified integer in the value field.",
                    "response_shape": {"value": "integer"},
                }},
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw",
                "dst": "%verified",
                "rules": [
                    {"type": "json_object"},
                    {"type": "exact_keys", "value": ["value"]},
                    {"type": "field_equals", "path": "value", "value": 7},
                ],
            }},
            {"op": "ret", "args": {"src": "%verified"}},
        ],
    })


def execution_fixture(
    *,
    include_native: bool,
    native_valid: bool = True,
    native_fails: bool = False,
    managed: tuple[dict[str, Any], ...] = ({"name": "impl.download", "source": True},),
) -> tuple[CapabilityDataflowProgram, UnifiedCapabilityHost, CapabilityRegistry]:
    registry = build_registry()
    authorizations: dict[str, ManagedSemanticAuthorization] = {}
    for item in managed:
        name = str(item["name"])
        authorizations[name] = add_managed_candidate(registry, **item)
    if not registry.manifests:
        # Build an exact manifest even when the negative fixture has no implementations.
        from vdnc_vm.manifests import CapabilityManifest
        manifest = CapabilityManifest.from_contract(
            portable_request().contract.capability_id,
            MANAGED_CONTRACT,
            registry.schemas,
            registry.verifiers,
        )
    else:
        manifest = next(iter(registry.manifests.values()))
    contract = UnifiedCapabilityContract(portable_request(), manifest)
    portable = candidate(
        "linux", "chrome", semantic_passed=native_valid, native_passed=native_valid
    )
    native_candidates = (portable,) if include_native else ()

    def native_handler(_request: Mapping[str, Any]) -> dict[str, int]:
        if native_fails:
            raise RuntimeError("native execution failed")
        return {"value": 7}

    handlers = {portable.semantic_evidence.evidence_digest: native_handler} if include_native else {}
    host = UnifiedCapabilityHost(
        portable_verifier=vm().verifier,
        managed_registry=registry,
        host_platform_id="linux",
        expected_nonce=NONCE,
    )
    host.register(UnifiedCapabilitySpec(
        contract, native_candidates, handlers, authorizations
    ))
    return unified_program(contract), host, registry


def run_vm(program: CapabilityDataflowProgram, host: UnifiedCapabilityHost):
    return CapabilityDataflowVM(host, lease_resolver=host).run(program)
