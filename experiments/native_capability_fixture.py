from __future__ import annotations

from dataclasses import replace

from vdnc_vm.native_capability import (
    NativeCapabilityAttestation,
    NativeCapabilityContract,
    NativeCapabilityObservation,
    NativeCapabilityResolver,
    NativeCapabilityTrustStore,
    NativeCapabilityVerifier,
    NativeChallengeEvidence,
)

NONCE = "exp049-frozen-nonce"
APPLE_ADAPTER = "vdnc.adapter.apple-foundation-models/v1"
CHROME_ADAPTER = "vdnc.adapter.chrome-language-model/v1"
WEBNN_ADAPTER = "vdnc.adapter.webnn/v1"
REMOTE_ADAPTER = "vdnc.adapter.remote-test/v1"


def text_contract(**overrides) -> NativeCapabilityContract:
    base = NativeCapabilityContract(
        capability_id="neural.text.generate",
        input_modalities=("text",),
        output_modalities=("text",),
        languages=("en",),
        min_context_tokens=2048,
        required_features=("guided_generation",),
        locality="local_only",
        allow_platform_managed_download=False,
        require_offline_challenge=True,
    )
    return replace(base, **overrides)


def tensor_contract() -> NativeCapabilityContract:
    return NativeCapabilityContract(
        capability_id="neural.tensor.graph.execute",
        input_modalities=("tensor",),
        output_modalities=("tensor",),
        min_context_tokens=0,
        locality="local_only",
        require_offline_challenge=True,
    )


def observation(provider: str, *, nonce: str = NONCE, live: bool = True, availability: str = "available",
                locality: str | None = None, context_tokens: int | None = None, features: tuple[str, ...] | None = None,
                capability_ids: tuple[str, ...] | None = None, adapter_id: str | None = None,
                platform_managed_download: bool | None = None) -> NativeCapabilityObservation:
    if provider == "apple":
        return NativeCapabilityObservation(
            provider_id="apple.system-language-model",
            adapter_id=adapter_id or APPLE_ADAPTER,
            api_surface="FoundationModels.SystemLanguageModel",
            capability_ids=capability_ids or ("neural.text.generate",),
            availability=availability,
            locality=locality or "on_device",
            input_modalities=("text",), output_modalities=("text",),
            languages=("en", "fr", "de", "es", "ja"),
            context_tokens=4096 if context_tokens is None else context_tokens,
            features=features or ("guided_generation", "tool_calling"),
            platform_managed_download=False if platform_managed_download is None else platform_managed_download,
            probe_nonce=nonce, live_probe=live,
            metadata={"source": "system_api", "model_identity_exposed_to_application": False},
        )
    if provider == "chrome":
        return NativeCapabilityObservation(
            provider_id="chrome.language-model",
            adapter_id=adapter_id or CHROME_ADAPTER,
            api_surface="globalThis.LanguageModel",
            capability_ids=capability_ids or ("neural.text.generate",),
            availability=availability,
            locality=locality or "platform_managed_local",
            input_modalities=("text", "image", "audio"), output_modalities=("text",),
            languages=("en", "fr", "de", "es", "ja"),
            context_tokens=4096 if context_tokens is None else context_tokens,
            features=features or ("guided_generation",),
            platform_managed_download=True if platform_managed_download is None else platform_managed_download,
            probe_nonce=nonce, live_probe=live,
            metadata={"source": "browser_api", "model_identity_exposed_to_application": False},
        )
    if provider == "webnn":
        return NativeCapabilityObservation(
            provider_id="webnn.graph-runtime",
            adapter_id=adapter_id or WEBNN_ADAPTER,
            api_surface="navigator.ml",
            capability_ids=capability_ids or ("neural.tensor.graph.execute",),
            availability=availability,
            locality=locality or "platform_managed_local",
            input_modalities=("tensor",), output_modalities=("tensor",), languages=(),
            context_tokens=0,
            features=features or ("hardware_abstracted_graph_execution",),
            platform_managed_download=False,
            probe_nonce=nonce, live_probe=live,
            metadata={"source": "webnn", "is_model_capability": False},
        )
    if provider == "remote":
        return NativeCapabilityObservation(
            provider_id="remote.example-provider",
            adapter_id=adapter_id or REMOTE_ADAPTER,
            api_surface="https://example.invalid/infer",
            capability_ids=capability_ids or ("neural.text.generate",),
            availability=availability,
            locality=locality or "remote",
            input_modalities=("text",), output_modalities=("text",), languages=("en",),
            context_tokens=32768 if context_tokens is None else context_tokens,
            features=features or ("guided_generation", "reasoning", "tool_calling"),
            platform_managed_download=False,
            probe_nonce=nonce, live_probe=live,
            metadata={"source": "network_api"},
        )
    raise ValueError(provider)


def challenge(provider: str, *, nonce: str = NONCE, passed: bool = True, executed: bool = True,
              offline: bool = True, remote_calls: int = 0) -> NativeChallengeEvidence:
    provider_id = observation(provider, nonce=nonce).provider_id
    return NativeChallengeEvidence(
        provider_id=provider_id,
        probe_nonce=nonce,
        executed=executed,
        passed=passed,
        offline=offline,
        remote_inference_requests=remote_calls,
        checks={"schema": passed, "semantic_probe": passed},
        detail={"fixture": True},
    )


def attestation(provider: str, **kwargs) -> NativeCapabilityAttestation:
    obs_keys = {"nonce", "live", "availability", "locality", "context_tokens", "features", "capability_ids", "adapter_id", "platform_managed_download"}
    ch_keys = {"nonce", "passed", "executed", "offline", "remote_calls"}
    obs_kwargs = {k: v for k, v in kwargs.items() if k in obs_keys}
    ch_kwargs = {k: v for k, v in kwargs.items() if k in ch_keys}
    obs = observation(provider, **obs_kwargs)
    # If caller customizes adapter/provider observation only, challenge still binds to that provider ID.
    ch = challenge(provider, **ch_kwargs)
    return NativeCapabilityAttestation.create(obs, ch)


def resolver(*, trust_remote: bool = False) -> NativeCapabilityResolver:
    ids = [APPLE_ADAPTER, CHROME_ADAPTER, WEBNN_ADAPTER]
    if trust_remote:
        ids.append(REMOTE_ADAPTER)
    return NativeCapabilityResolver(NativeCapabilityVerifier(NativeCapabilityTrustStore(ids)))
