from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Iterable, Mapping


_READY = {"available"}
_LOCAL = {"on_device", "platform_managed_local", "vm_local"}


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha(value: object) -> str:
    return hashlib.sha256(_canon(value)).hexdigest()


@dataclass(frozen=True)
class NativeCapabilityContract:
    capability_id: str
    input_modalities: tuple[str, ...] = ("text",)
    output_modalities: tuple[str, ...] = ("text",)
    languages: tuple[str, ...] = ("en",)
    min_context_tokens: int = 0
    required_features: tuple[str, ...] = ()
    locality: str = "local_only"  # local_only | any
    allow_platform_managed_download: bool = False
    require_offline_challenge: bool = True

    def as_dict(self) -> dict:
        return {
            "capability_id": self.capability_id,
            "input_modalities": list(self.input_modalities),
            "output_modalities": list(self.output_modalities),
            "languages": list(self.languages),
            "min_context_tokens": self.min_context_tokens,
            "required_features": list(self.required_features),
            "locality": self.locality,
            "allow_platform_managed_download": self.allow_platform_managed_download,
            "require_offline_challenge": self.require_offline_challenge,
        }


@dataclass(frozen=True)
class NativeCapabilityObservation:
    provider_id: str
    adapter_id: str
    api_surface: str
    capability_ids: tuple[str, ...]
    availability: str
    locality: str
    input_modalities: tuple[str, ...]
    output_modalities: tuple[str, ...]
    languages: tuple[str, ...] = ()
    context_tokens: int = 0
    features: tuple[str, ...] = ()
    platform_managed_download: bool = False
    probe_nonce: str = ""
    live_probe: bool = True
    metadata: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "adapter_id": self.adapter_id,
            "api_surface": self.api_surface,
            "capability_ids": list(self.capability_ids),
            "availability": self.availability,
            "locality": self.locality,
            "input_modalities": list(self.input_modalities),
            "output_modalities": list(self.output_modalities),
            "languages": list(self.languages),
            "context_tokens": self.context_tokens,
            "features": list(self.features),
            "platform_managed_download": self.platform_managed_download,
            "probe_nonce": self.probe_nonce,
            "live_probe": self.live_probe,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class NativeChallengeEvidence:
    provider_id: str
    probe_nonce: str
    executed: bool
    passed: bool
    offline: bool
    remote_inference_requests: int
    checks: Mapping[str, bool] = field(default_factory=dict)
    detail: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "probe_nonce": self.probe_nonce,
            "executed": self.executed,
            "passed": self.passed,
            "offline": self.offline,
            "remote_inference_requests": self.remote_inference_requests,
            "checks": dict(self.checks),
            "detail": dict(self.detail),
        }


@dataclass(frozen=True)
class NativeCapabilityAttestation:
    observation: NativeCapabilityObservation
    challenge: NativeChallengeEvidence
    observation_digest: str
    challenge_digest: str
    attestation_digest: str

    @classmethod
    def create(cls, observation: NativeCapabilityObservation, challenge: NativeChallengeEvidence) -> "NativeCapabilityAttestation":
        od = _sha(observation.as_dict())
        cd = _sha(challenge.as_dict())
        ad = _sha({"observation_digest": od, "challenge_digest": cd})
        return cls(observation, challenge, od, cd, ad)


@dataclass(frozen=True)
class NativeCapabilityBinding:
    provider_id: str
    adapter_id: str
    api_surface: str
    attestation_digest: str
    opaque_handle: str

    def as_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "adapter_id": self.adapter_id,
            "api_surface": self.api_surface,
            "attestation_digest": self.attestation_digest,
            "opaque_handle": self.opaque_handle,
        }


@dataclass(frozen=True)
class VerificationResult:
    eligible: bool
    reasons: tuple[str, ...]


class NativeCapabilityTrustStore:
    """Trusts VM adapters, never provider self-declarations or app-supplied JSON."""

    def __init__(self, trusted_adapter_ids: Iterable[str] = ()):  # code identity stand-in for this experiment
        self._trusted = set(trusted_adapter_ids)

    def trust(self, adapter_id: str) -> None:
        self._trusted.add(adapter_id)

    def is_trusted(self, adapter_id: str) -> bool:
        return adapter_id in self._trusted


class NativeCapabilityVerifier:
    def __init__(self, trust_store: NativeCapabilityTrustStore):
        self.trust_store = trust_store

    def verify(
        self,
        contract: NativeCapabilityContract,
        attestation: NativeCapabilityAttestation,
        *,
        expected_nonce: str,
    ) -> VerificationResult:
        obs = attestation.observation
        ch = attestation.challenge
        reasons: list[str] = []

        # Recompute all content bindings: callers cannot mutate evidence after the fact.
        recomputed = NativeCapabilityAttestation.create(obs, ch)
        if recomputed.attestation_digest != attestation.attestation_digest:
            reasons.append("attestation_digest_mismatch")
        if not self.trust_store.is_trusted(obs.adapter_id):
            reasons.append("adapter_untrusted")
        if not obs.live_probe:
            reasons.append("not_live_probe")
        if not expected_nonce or obs.probe_nonce != expected_nonce or ch.probe_nonce != expected_nonce:
            reasons.append("probe_nonce_mismatch")
        if obs.provider_id != ch.provider_id:
            reasons.append("provider_binding_mismatch")
        if contract.capability_id not in obs.capability_ids:
            reasons.append("capability_missing")

        if obs.availability not in _READY:
            if obs.availability in {"downloadable", "downloading"} and contract.allow_platform_managed_download:
                reasons.append("provider_not_ready_after_allowed_provisioning")
            else:
                reasons.append("provider_not_ready")

        if contract.locality == "local_only" and obs.locality not in _LOCAL:
            reasons.append("locality_not_verified_local")
        if not set(contract.input_modalities).issubset(obs.input_modalities):
            reasons.append("input_modality_missing")
        if not set(contract.output_modalities).issubset(obs.output_modalities):
            reasons.append("output_modality_missing")
        if contract.languages and obs.languages and not set(contract.languages).issubset(obs.languages):
            reasons.append("language_missing")
        if obs.context_tokens < contract.min_context_tokens:
            reasons.append("context_too_small")
        if not set(contract.required_features).issubset(obs.features):
            reasons.append("feature_missing")

        if not ch.executed:
            reasons.append("challenge_not_executed")
        if not ch.passed:
            reasons.append("challenge_failed")
        if ch.remote_inference_requests != 0:
            reasons.append("remote_inference_observed")
        if contract.require_offline_challenge and not ch.offline:
            reasons.append("offline_challenge_missing")

        return VerificationResult(not reasons, tuple(reasons))


class NativeCapabilityResolver:
    def __init__(self, verifier: NativeCapabilityVerifier):
        self.verifier = verifier

    @staticmethod
    def _rank(attestation: NativeCapabilityAttestation) -> tuple[int, int, str]:
        obs = attestation.observation
        locality_rank = {"on_device": 0, "platform_managed_local": 1, "vm_local": 2}.get(obs.locality, 9)
        # Prefer smaller sufficient context only after locality; this avoids rewarding unverifiable excess.
        return locality_rank, obs.context_tokens, obs.provider_id

    def resolve(
        self,
        contract: NativeCapabilityContract,
        attestations: Iterable[NativeCapabilityAttestation],
        *,
        expected_nonce: str,
    ) -> tuple[NativeCapabilityBinding | None, list[dict]]:
        eligible: list[NativeCapabilityAttestation] = []
        audit: list[dict] = []
        for attestation in attestations:
            result = self.verifier.verify(contract, attestation, expected_nonce=expected_nonce)
            audit.append({
                "provider_id": attestation.observation.provider_id,
                "adapter_id": attestation.observation.adapter_id,
                "eligible": result.eligible,
                "reasons": list(result.reasons),
                "attestation_digest": attestation.attestation_digest,
            })
            if result.eligible:
                eligible.append(attestation)
        if not eligible:
            return None, audit
        selected = sorted(eligible, key=self._rank)[0]
        obs = selected.observation
        handle = _sha({
            "provider_id": obs.provider_id,
            "adapter_id": obs.adapter_id,
            "attestation_digest": selected.attestation_digest,
            "capability_id": contract.capability_id,
            "nonce": expected_nonce,
        })[:32]
        return NativeCapabilityBinding(
            provider_id=obs.provider_id,
            adapter_id=obs.adapter_id,
            api_surface=obs.api_surface,
            attestation_digest=selected.attestation_digest,
            opaque_handle=handle,
        ), audit
