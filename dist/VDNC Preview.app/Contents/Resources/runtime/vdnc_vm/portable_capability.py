from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from vdnc_vm.native_capability import (
    NativeCapabilityAttestation,
    NativeCapabilityBinding,
    NativeCapabilityContract,
    NativeCapabilityVerifier,
)


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha(value: object) -> str:
    return hashlib.sha256(_canon(value)).hexdigest()


@dataclass(frozen=True)
class PortableCapabilityRequest:
    """Provider/OS/model-blind application request.

    The app states capability semantics. Host/platform selection is VM-owned state and is
    intentionally absent from this object.
    """

    contract: NativeCapabilityContract
    semantic_profile_id: str = "vdnc.text.generate.structured.v1"

    def as_dict(self) -> dict:
        return {
            "contract": self.contract.as_dict(),
            "semantic_profile_id": self.semantic_profile_id,
        }

    @property
    def contract_digest(self) -> str:
        return _sha(self.as_dict())


@dataclass(frozen=True)
class PortableSemanticEvidence:
    semantic_profile_id: str
    provider_id: str
    probe_nonce: str
    native_attestation_digest: str
    executed: bool
    passed: bool
    remote_inference_requests: int
    checks: Mapping[str, bool] = field(default_factory=dict)
    public_surface_provider_free: bool = True
    detail: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "semantic_profile_id": self.semantic_profile_id,
            "provider_id": self.provider_id,
            "probe_nonce": self.probe_nonce,
            "native_attestation_digest": self.native_attestation_digest,
            "executed": self.executed,
            "passed": self.passed,
            "remote_inference_requests": self.remote_inference_requests,
            "checks": dict(self.checks),
            "public_surface_provider_free": self.public_surface_provider_free,
            "detail": dict(self.detail),
        }

    @property
    def evidence_digest(self) -> str:
        return _sha(self.as_dict())


@dataclass(frozen=True)
class PlatformCapabilityCandidate:
    platform_id: str
    native_attestation: NativeCapabilityAttestation
    semantic_evidence: PortableSemanticEvidence

    def as_dict(self) -> dict:
        return {
            "platform_id": self.platform_id,
            "native_attestation_digest": self.native_attestation.attestation_digest,
            "semantic_evidence_digest": self.semantic_evidence.evidence_digest,
        }


@dataclass(frozen=True)
class PortableCapabilityLease:
    """The only binding object intended for application code.

    Deliberately omits OS, provider, model, adapter and API-surface identity.
    """

    capability_id: str
    contract_digest: str
    semantic_profile_id: str
    semantic_evidence_digest: str
    opaque_handle: str

    def as_dict(self) -> dict:
        return {
            "capability_id": self.capability_id,
            "contract_digest": self.contract_digest,
            "semantic_profile_id": self.semantic_profile_id,
            "semantic_evidence_digest": self.semantic_evidence_digest,
            "opaque_handle": self.opaque_handle,
        }


@dataclass(frozen=True)
class PortableVerificationResult:
    eligible: bool
    reasons: tuple[str, ...]
    native_binding: NativeCapabilityBinding | None = None


class CrossPlatformCapabilityVerifier:
    def __init__(self, native_verifier: NativeCapabilityVerifier, *, trusted_platform_ids: Iterable[str]):
        self.native_verifier = native_verifier
        self.trusted_platform_ids = set(trusted_platform_ids)

    def verify(
        self,
        request: PortableCapabilityRequest,
        candidate: PlatformCapabilityCandidate,
        *,
        host_platform_id: str,
        expected_nonce: str,
    ) -> PortableVerificationResult:
        reasons: list[str] = []
        att = candidate.native_attestation
        obs = att.observation
        sem = candidate.semantic_evidence

        if candidate.platform_id not in self.trusted_platform_ids:
            reasons.append("platform_adapter_untrusted")
        if candidate.platform_id != host_platform_id:
            reasons.append("candidate_not_for_current_host")

        native = self.native_verifier.verify(request.contract, att, expected_nonce=expected_nonce)
        reasons.extend(native.reasons)

        if sem.semantic_profile_id != request.semantic_profile_id:
            reasons.append("semantic_profile_mismatch")
        if sem.provider_id != obs.provider_id:
            reasons.append("semantic_provider_binding_mismatch")
        if sem.probe_nonce != expected_nonce:
            reasons.append("semantic_nonce_mismatch")
        if sem.native_attestation_digest != att.attestation_digest:
            reasons.append("semantic_native_binding_mismatch")
        if not sem.executed:
            reasons.append("semantic_challenge_not_executed")
        if not sem.passed:
            reasons.append("semantic_challenge_failed")
        if sem.remote_inference_requests != 0:
            reasons.append("semantic_remote_inference_observed")
        if not sem.public_surface_provider_free:
            reasons.append("provider_identity_leaked_to_application")
        failed_checks = sorted(k for k, v in sem.checks.items() if not v)
        if failed_checks:
            reasons.append("semantic_invariant_failed:" + ",".join(failed_checks))

        native_binding = None
        if not reasons:
            # Internal binding retains provider identity for audit/execution. It is never
            # returned to application code by CrossPlatformCapabilityVM.bind().
            native_binding = NativeCapabilityBinding(
                provider_id=obs.provider_id,
                adapter_id=obs.adapter_id,
                api_surface=obs.api_surface,
                attestation_digest=att.attestation_digest,
                opaque_handle=_sha({
                    "provider_id": obs.provider_id,
                    "adapter_id": obs.adapter_id,
                    "attestation_digest": att.attestation_digest,
                    "nonce": expected_nonce,
                })[:32],
            )

        return PortableVerificationResult(not reasons, tuple(reasons), native_binding)


class CrossPlatformCapabilityVM:
    def __init__(self, verifier: CrossPlatformCapabilityVerifier):
        self.verifier = verifier

    @staticmethod
    def _rank(candidate: PlatformCapabilityCandidate) -> tuple[int, int, str]:
        obs = candidate.native_attestation.observation
        locality_rank = {"on_device": 0, "platform_managed_local": 1, "vm_local": 2}.get(obs.locality, 9)
        return locality_rank, obs.context_tokens, obs.provider_id

    def bind(
        self,
        request: PortableCapabilityRequest,
        candidates: Iterable[PlatformCapabilityCandidate],
        *,
        host_platform_id: str,
        expected_nonce: str,
    ) -> tuple[PortableCapabilityLease | None, list[dict]]:
        eligible: list[tuple[PlatformCapabilityCandidate, PortableVerificationResult]] = []
        audit: list[dict] = []

        for candidate in candidates:
            result = self.verifier.verify(
                request, candidate,
                host_platform_id=host_platform_id,
                expected_nonce=expected_nonce,
            )
            obs = candidate.native_attestation.observation
            audit.append({
                "platform_id": candidate.platform_id,
                "provider_id": obs.provider_id,
                "adapter_id": obs.adapter_id,
                "eligible": result.eligible,
                "reasons": list(result.reasons),
                "native_attestation_digest": candidate.native_attestation.attestation_digest,
                "semantic_evidence_digest": candidate.semantic_evidence.evidence_digest,
            })
            if result.eligible:
                eligible.append((candidate, result))

        if not eligible:
            return None, audit

        candidate, internal = sorted(eligible, key=lambda x: self._rank(x[0]))[0]
        sem = candidate.semantic_evidence
        # Public handle is intentionally based on contract + verified evidence, not model name.
        # Provider changes are allowed to produce a new handle while preserving the same public schema.
        handle = _sha({
            "contract_digest": request.contract_digest,
            "semantic_evidence_digest": sem.evidence_digest,
            "native_binding_handle": internal.native_binding.opaque_handle if internal.native_binding else "",
            "nonce": expected_nonce,
        })[:32]
        return PortableCapabilityLease(
            capability_id=request.contract.capability_id,
            contract_digest=request.contract_digest,
            semantic_profile_id=request.semantic_profile_id,
            semantic_evidence_digest=sem.evidence_digest,
            opaque_handle=handle,
        ), audit
