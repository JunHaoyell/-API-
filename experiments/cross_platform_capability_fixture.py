from __future__ import annotations

from dataclasses import replace

from experiments.native_capability_fixture import (
    APPLE_ADAPTER,
    CHROME_ADAPTER,
    NONCE,
    challenge,
    observation,
    text_contract,
)
from vdnc_vm.native_capability import (
    NativeCapabilityAttestation,
    NativeCapabilityObservation,
    NativeCapabilityTrustStore,
    NativeCapabilityVerifier,
)
from vdnc_vm.portable_capability import (
    CrossPlatformCapabilityVM,
    CrossPlatformCapabilityVerifier,
    PlatformCapabilityCandidate,
    PortableCapabilityRequest,
    PortableSemanticEvidence,
)

SEMANTIC_PROFILE = "vdnc.text.generate.structured.v1"
WINDOWS_PHI_ADAPTER = "vdnc.adapter.windows-ai-phi-silica/v1"
WINDOWS_AION_ADAPTER = "vdnc.adapter.windows-ai-aion-instruct/v1"
FOUNDRY_ADAPTER = "vdnc.adapter.foundry-local/v1"
TRUSTED_PLATFORMS = ("macos", "windows", "linux")


def portable_request(**contract_overrides) -> PortableCapabilityRequest:
    return PortableCapabilityRequest(text_contract(**contract_overrides), SEMANTIC_PROFILE)


def _windows_observation(provider: str, *, nonce: str = NONCE, availability: str = "available",
                         adapter_id: str | None = None, locality: str = "on_device",
                         context_tokens: int = 4096, features: tuple[str, ...] = ("guided_generation",)) -> NativeCapabilityObservation:
    if provider == "phi":
        provider_id = "windows.ai.phi-silica"
        default_adapter = WINDOWS_PHI_ADAPTER
        surface = "Microsoft.Windows.AI.Text.LanguageModel"
        model_generation = "phi-silica"
    elif provider == "aion":
        provider_id = "windows.ai.aion-instruct"
        default_adapter = WINDOWS_AION_ADAPTER
        surface = "Microsoft.Windows.AI.Text.LanguageModel"
        model_generation = "aion-instruct"
    else:
        raise ValueError(provider)
    return NativeCapabilityObservation(
        provider_id=provider_id,
        adapter_id=adapter_id or default_adapter,
        api_surface=surface,
        capability_ids=("neural.text.generate",),
        availability=availability,
        locality=locality,
        input_modalities=("text",),
        output_modalities=("text",),
        languages=("en",),
        context_tokens=context_tokens,
        features=features,
        platform_managed_download=False,
        probe_nonce=nonce,
        live_probe=True,
        metadata={
            "source": "windows_ai_api",
            "model_generation": model_generation,
            "model_identity_exposed_to_application": False,
        },
    )


def _foundry_observation(*, nonce: str = NONCE, availability: str = "available",
                         adapter_id: str = FOUNDRY_ADAPTER, context_tokens: int = 4096) -> NativeCapabilityObservation:
    return NativeCapabilityObservation(
        provider_id="foundry-local.catalog-selected",
        adapter_id=adapter_id,
        api_surface="Microsoft.AI.Foundry.Local",
        capability_ids=("neural.text.generate",),
        availability=availability,
        locality="vm_local",
        input_modalities=("text",),
        output_modalities=("text",),
        languages=("en",),
        context_tokens=context_tokens,
        features=("guided_generation",),
        platform_managed_download=True,
        probe_nonce=nonce,
        live_probe=True,
        metadata={"source": "embedded_local_runtime", "model_identity_exposed_to_application": False},
    )


def native_attestation(kind: str, *, nonce: str = NONCE, availability: str = "available",
                       passed: bool = True, executed: bool = True, offline: bool = True,
                       remote_calls: int = 0, adapter_id: str | None = None,
                       context_tokens: int = 4096) -> NativeCapabilityAttestation:
    if kind in {"apple", "chrome"}:
        obs = observation(kind, nonce=nonce, availability=availability,
                          adapter_id=adapter_id, context_tokens=context_tokens)
        ch = challenge(kind, nonce=nonce, passed=passed, executed=executed,
                       offline=offline, remote_calls=remote_calls)
        return NativeCapabilityAttestation.create(obs, ch)
    if kind in {"phi", "aion"}:
        obs = _windows_observation(kind, nonce=nonce, availability=availability,
                                   adapter_id=adapter_id, context_tokens=context_tokens)
    elif kind == "foundry":
        obs = _foundry_observation(nonce=nonce, availability=availability,
                                   adapter_id=adapter_id or FOUNDRY_ADAPTER, context_tokens=context_tokens)
    else:
        raise ValueError(kind)
    from vdnc_vm.native_capability import NativeChallengeEvidence
    ch = NativeChallengeEvidence(
        provider_id=obs.provider_id,
        probe_nonce=nonce,
        executed=executed,
        passed=passed,
        offline=offline,
        remote_inference_requests=remote_calls,
        checks={"schema": passed, "semantic_probe": passed},
        detail={"fixture": True, "kind": kind},
    )
    return NativeCapabilityAttestation.create(obs, ch)


def candidate(platform: str, kind: str, *, semantic_profile: str = SEMANTIC_PROFILE,
              nonce: str = NONCE, availability: str = "available", native_passed: bool = True,
              semantic_passed: bool = True, semantic_executed: bool = True,
              semantic_remote_calls: int = 0, public_surface_provider_free: bool = True,
              semantic_checks: dict[str, bool] | None = None,
              adapter_id: str | None = None, context_tokens: int = 4096) -> PlatformCapabilityCandidate:
    att = native_attestation(kind, nonce=nonce, availability=availability, passed=native_passed,
                             adapter_id=adapter_id, context_tokens=context_tokens)
    checks = semantic_checks or {
        "structured_output": semantic_passed,
        "semantic_invariant": semantic_passed,
        "capability_id_stable": semantic_passed,
    }
    sem = PortableSemanticEvidence(
        semantic_profile_id=semantic_profile,
        provider_id=att.observation.provider_id,
        probe_nonce=nonce,
        native_attestation_digest=att.attestation_digest,
        executed=semantic_executed,
        passed=semantic_passed,
        remote_inference_requests=semantic_remote_calls,
        checks=checks,
        public_surface_provider_free=public_surface_provider_free,
        detail={"fixture": True, "platform": platform, "backend_kind": kind},
    )
    return PlatformCapabilityCandidate(platform, att, sem)


def vm(*, trusted_platforms=TRUSTED_PLATFORMS) -> CrossPlatformCapabilityVM:
    trust = NativeCapabilityTrustStore([
        APPLE_ADAPTER,
        CHROME_ADAPTER,
        WINDOWS_PHI_ADAPTER,
        WINDOWS_AION_ADAPTER,
        FOUNDRY_ADAPTER,
    ])
    verifier = CrossPlatformCapabilityVerifier(
        NativeCapabilityVerifier(trust),
        trusted_platform_ids=trusted_platforms,
    )
    return CrossPlatformCapabilityVM(verifier)
