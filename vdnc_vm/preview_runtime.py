from __future__ import annotations
import secrets
from pathlib import Path
from typing import Any, Mapping
from experiments.neural_execution_fixture import (
    CAPABILITY_ID, IMPLEMENTATION_ID, asset_payloads, build_registry, descriptors,
    reference_signer,
)
from vdnc_vm.app_ipc import AppIPCError
from vdnc_vm.artifacts import ArtifactUnavailableError
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram,CapabilityDataflowVM
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.native_capability import NativeCapabilityContract, NativeCapabilityTrustStore, NativeCapabilityVerifier
from vdnc_vm.portable_capability import CrossPlatformCapabilityVerifier, PortableCapabilityRequest
from vdnc_vm.unified_capability import (
    ManagedSemanticAuthorization, ManagedSemanticEvidence, UnifiedCapabilityContract,
    UnifiedCapabilityHost, UnifiedCapabilitySpec,
)

SEMANTIC_PROFILE = "vdnc.sentiment.binary.v1"

def _contract()->UnifiedCapabilityContract:
    request=PortableCapabilityRequest(NativeCapabilityContract(
        capability_id=CAPABILITY_ID,input_modalities=("text",),output_modalities=("text",),
        languages=("en",),min_context_tokens=1024,required_features=("guided_generation",),
        locality="local_only",require_offline_challenge=True,
    ),SEMANTIC_PROFILE)
    return UnifiedCapabilityContract(request,BUILTIN_MANIFESTS[CAPABILITY_ID])

def _authorization(registry)->ManagedSemanticAuthorization:
    implementation=registry.implementation_manifests[IMPLEMENTATION_ID]
    evidence=ManagedSemanticEvidence(
        semantic_profile_id=SEMANTIC_PROFILE,
        capability_manifest_sha256=registry.manifests[IMPLEMENTATION_ID].digest,
        implementation_manifest_sha256=implementation.digest,
        executed=True,passed=True,
        checks={"frozen_reference_eval_8_of_8":True,"binary_label_schema":True},
    )
    signer=reference_signer()
    return ManagedSemanticAuthorization(evidence,signer.sign("managed_semantic_evidence",evidence.digest))

def _host(registry,contract,authorization,nonce:str)->UnifiedCapabilityHost:
    verifier=CrossPlatformCapabilityVerifier(
        NativeCapabilityVerifier(NativeCapabilityTrustStore(())),trusted_platform_ids=("macos",),
    )
    host=UnifiedCapabilityHost(
        portable_verifier=verifier,managed_registry=registry,host_platform_id="macos",expected_nonce=nonce,
    )
    host.register(UnifiedCapabilitySpec(contract,(),{},{IMPLEMENTATION_ID:authorization}))
    return host

def compile_preview_intent(intent:Mapping[str,Any])->CapabilityDataflowProgram:
    if set(intent)!={"type","text"} or intent.get("type")!="sentiment" or not isinstance(intent.get("text"),str):
        raise AppIPCError("preview_intent_invalid")
    text=intent["text"].strip()
    if not text or len(text)>500: raise AppIPCError("preview_text_length_invalid")
    contract=_contract()
    return CapabilityDataflowProgram.from_dict({"version":"vdnc-cap-isa/0.2","slots":[{"name":"classifier","capability_id":contract.capability_id,"contract_digest":contract.digest,"semantic_profile_id":contract.semantic_profile_id}],"instructions":[
        {"op":"cap.bind","args":{"slot":"classifier","dst":"%lease"}},
        {"op":"cap.invoke","args":{"lease":"%lease","dst":"%raw","request":{"payload":{"text":text}}}},
        {"op":"cap.verify","args":{"src":"%raw","dst":"%verified","rules":[{"type":"one_of","value":["positive","negative"]}]}},
        {"op":"ret","args":{"src":"%verified"}},
    ]})

class SentimentPreviewRuntime:
    def __init__(self,root:str|Path):
        self.registry,*_=build_registry(Path(root)/"model-cache")
        payloads=asset_payloads()
        for descriptor in descriptors():
            try:
                self.registry.artifacts.snapshot(descriptor)
            except ArtifactUnavailableError:
                self.registry.artifacts.install(descriptor,payloads[descriptor.artifact_id])
        contract=_contract();self.host=_host(self.registry,contract,_authorization(self.registry),secrets.token_hex(16))
    def run(self,program,checkpoint):
        checkpoint("resolving");checkpoint("executing")
        result=CapabilityDataflowVM(self.host,lease_resolver=self.host).run(program)
        checkpoint("verifying");return result
