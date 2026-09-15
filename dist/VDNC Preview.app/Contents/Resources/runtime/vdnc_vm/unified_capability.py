from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .capabilities import CapabilityError, CapabilityRegistry
from .capability_dataflow import DataflowCapabilitySlot
from .implementation_manifests import ImplementationManifest
from .manifests import CapabilityManifest
from .portable_capability import (
    CrossPlatformCapabilityVerifier,
    PlatformCapabilityCandidate,
    PortableCapabilityLease,
    PortableCapabilityRequest,
)
from .publisher_trust import PublisherTrustError, SignedDigestEnvelope
from .schema import AcceptanceRule, StepSpec


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha(value: object) -> str:
    return hashlib.sha256(_canon(value)).hexdigest()


class UnifiedCapabilityError(RuntimeError):
    def __init__(self, message: str, *, status: str, attempted_witnesses: int = 0) -> None:
        super().__init__(message)
        self.status = status
        self.attempted_witnesses = attempted_witnesses


@dataclass(frozen=True)
class UnifiedCapabilityContract:
    """Provider-blind commitment joining native and managed trust domains.

    The digest commits the exact native contract and the exact managed capability
    manifest. A route can therefore change from a platform implementation to a
    downloaded implementation without weakening or silently changing semantics.
    """

    native_request: PortableCapabilityRequest
    managed_manifest: CapabilityManifest
    version: str = "vdnc.unified-capability-contract/1"

    def __post_init__(self) -> None:
        if self.native_request.contract.capability_id != self.managed_manifest.capability_id:
            raise UnifiedCapabilityError(
                "native and managed capability identifiers differ",
                status="unified_capability_id_mismatch",
            )

    @property
    def capability_id(self) -> str:
        return self.native_request.contract.capability_id

    @property
    def semantic_profile_id(self) -> str:
        return self.native_request.semantic_profile_id

    def as_dict(self) -> dict[str, str]:
        return {
            "version": self.version,
            "capability_id": self.capability_id,
            "semantic_profile_id": self.semantic_profile_id,
            "native_contract_digest": self.native_request.contract_digest,
            "managed_capability_manifest_sha256": self.managed_manifest.digest,
        }

    @property
    def digest(self) -> str:
        return _sha(self.as_dict())


@dataclass(frozen=True)
class ManagedSemanticEvidence:
    semantic_profile_id: str
    capability_manifest_sha256: str
    implementation_manifest_sha256: str
    executed: bool
    passed: bool
    checks: Mapping[str, bool] = field(default_factory=dict)
    version: str = "vdnc.managed-semantic-evidence/1"

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "semantic_profile_id": self.semantic_profile_id,
            "capability_manifest_sha256": self.capability_manifest_sha256,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
            "executed": self.executed,
            "passed": self.passed,
            "checks": dict(self.checks),
        }

    @property
    def digest(self) -> str:
        return "sha256:" + _sha(self.as_dict())


@dataclass(frozen=True)
class ManagedSemanticAuthorization:
    evidence: ManagedSemanticEvidence
    signature: SignedDigestEnvelope


NativeHandler = Callable[[Mapping[str, Any]], Any]


@dataclass(frozen=True)
class UnifiedCapabilitySpec:
    contract: UnifiedCapabilityContract
    native_candidates: tuple[PlatformCapabilityCandidate, ...] = ()
    native_handlers: Mapping[str, NativeHandler] = field(default_factory=dict, repr=False)
    managed_semantic_authorizations: Mapping[str, ManagedSemanticAuthorization] = field(
        default_factory=dict, repr=False
    )


@dataclass
class _BoundRoute:
    lease: PortableCapabilityLease
    spec: UnifiedCapabilitySpec
    native_candidate: PlatformCapabilityCandidate | None
    native_handler: NativeHandler | None
    managed_implementations: tuple[
        tuple[str, ImplementationManifest, ManagedSemanticAuthorization], ...
    ]


class UnifiedCapabilityHost:
    """Resolves and executes one opaque lease across native and managed routes.

    Native routes are re-attested at invocation. Managed routes use the existing
    signed resolver and ``CapabilityRegistry.execute`` path, which rechecks trust,
    freshness, resource policy, artifact digests and sandbox requirements before
    loader execution.
    """

    def __init__(
        self,
        *,
        portable_verifier: CrossPlatformCapabilityVerifier,
        managed_registry: CapabilityRegistry,
        host_platform_id: str,
        expected_nonce: str,
    ) -> None:
        self.portable_verifier = portable_verifier
        self.managed_registry = managed_registry
        self.host_platform_id = host_platform_id
        self.expected_nonce = expected_nonce
        self._specs: dict[str, UnifiedCapabilitySpec] = {}
        self._routes: dict[str, _BoundRoute] = {}
        self.last_bind_audit: dict[str, Any] = {}
        self.invocation_audit: list[dict[str, Any]] = []
        self.consensus_audit: list[dict[str, Any]] = []

    def register(self, spec: UnifiedCapabilitySpec) -> None:
        capability_id = spec.contract.capability_id
        if capability_id in self._specs:
            raise UnifiedCapabilityError(
                f"unified capability {capability_id!r} is already registered",
                status="unified_capability_duplicate",
            )
        self._specs[capability_id] = spec

    @staticmethod
    def _native_rank(candidate: PlatformCapabilityCandidate) -> tuple[int, int, str]:
        obs = candidate.native_attestation.observation
        locality = {"on_device": 0, "platform_managed_local": 1, "vm_local": 2}.get(obs.locality, 9)
        return locality, obs.context_tokens, obs.provider_id

    def _managed_semantic_status(
        self,
        spec: UnifiedCapabilitySpec,
        implementation_id: str,
        implementation: ImplementationManifest,
    ) -> str | None:
        authorization = spec.managed_semantic_authorizations.get(implementation_id)
        if authorization is None:
            return "managed_semantic_evidence_missing"
        evidence = authorization.evidence
        contract = spec.contract
        if evidence.semantic_profile_id != contract.semantic_profile_id:
            return "managed_semantic_profile_mismatch"
        if evidence.capability_manifest_sha256 != contract.managed_manifest.digest:
            return "managed_semantic_capability_binding_mismatch"
        if evidence.implementation_manifest_sha256 != implementation.digest:
            return "managed_semantic_implementation_binding_mismatch"
        if not evidence.executed:
            return "managed_semantic_challenge_not_executed"
        if not evidence.passed or not evidence.checks or not all(evidence.checks.values()):
            return "managed_semantic_challenge_failed"
        chain = self.managed_registry.publisher_chains.get(implementation_id)
        if chain is None or authorization.signature.publisher_id != chain.implementation.publisher_id:
            return "managed_semantic_publisher_mismatch"
        try:
            self.managed_registry.publisher_trust.verify(
                authorization.signature,
                expected_type="managed_semantic_evidence",
                expected_sha256=evidence.digest,
            )
        except PublisherTrustError as exc:
            return exc.status
        return None

    def resolve(self, slot: DataflowCapabilitySlot) -> PortableCapabilityLease | None:
        spec = self._specs.get(slot.capability_id)
        if spec is None:
            self.last_bind_audit = {"status": "unregistered_capability"}
            return None
        contract = spec.contract
        if slot.contract_digest != contract.digest:
            raise UnifiedCapabilityError(
                "dataflow slot does not match the unified contract digest",
                status="unified_contract_digest_mismatch",
            )
        if slot.semantic_profile_id != contract.semantic_profile_id:
            raise UnifiedCapabilityError(
                "dataflow slot does not match the unified semantic profile",
                status="unified_semantic_profile_mismatch",
            )

        native_eligible: list[tuple[PlatformCapabilityCandidate, NativeHandler]] = []
        native_audit: list[dict[str, Any]] = []
        for candidate in spec.native_candidates:
            result = self.portable_verifier.verify(
                contract.native_request,
                candidate,
                host_platform_id=self.host_platform_id,
                expected_nonce=self.expected_nonce,
            )
            handler = spec.native_handlers.get(candidate.semantic_evidence.evidence_digest)
            reasons = list(result.reasons)
            if result.eligible and handler is None:
                reasons.append("native_executor_unavailable")
            eligible = result.eligible and handler is not None
            native_audit.append({
                "provider_id": candidate.native_attestation.observation.provider_id,
                "eligible": eligible,
                "reasons": reasons,
                "semantic_evidence_digest": candidate.semantic_evidence.evidence_digest,
            })
            if eligible and handler is not None:
                native_eligible.append((candidate, handler))

        selected_native: PlatformCapabilityCandidate | None = None
        selected_handler: NativeHandler | None = None
        if native_eligible:
            selected_native, selected_handler = sorted(
                native_eligible, key=lambda item: self._native_rank(item[0])
            )[0]

        resolution = self.managed_registry.resolve_capability(
            contract.capability_id, contract.managed_manifest
        )
        managed_rows: list[tuple[str, ImplementationManifest, ManagedSemanticAuthorization]] = []
        managed_semantic_rejected: list[tuple[str, str]] = []
        for implementation_id in resolution.implementation_ids:
            implementation = self.managed_registry.implementation_manifests[implementation_id]
            status = self._managed_semantic_status(spec, implementation_id, implementation)
            if status is not None:
                managed_semantic_rejected.append((implementation_id, status))
                continue
            managed_rows.append((
                implementation_id,
                implementation,
                spec.managed_semantic_authorizations[implementation_id],
            ))
        managed_ids = tuple(row[0] for row in managed_rows)
        if selected_native is None and not managed_ids:
            self.last_bind_audit = {
                "status": "unavailable",
                "native": native_audit,
                "managed_rejected": list(resolution.rejected) + managed_semantic_rejected,
            }
            return None

        evidence = {
            "unified_contract_digest": contract.digest,
            "native_semantic_evidence_digest": (
                selected_native.semantic_evidence.evidence_digest if selected_native else None
            ),
            "managed_candidates": [
                {
                    "implementation_manifest_sha256": item.implementation_manifest_sha256,
                    "state": item.state,
                }
                for item in resolution.candidates
            ],
        }
        evidence_digest = _sha(evidence)
        handle = _sha({
            "contract_digest": contract.digest,
            "evidence_digest": evidence_digest,
            "nonce": self.expected_nonce,
            "salt": secrets.token_hex(16),
        })[:32]
        lease = PortableCapabilityLease(
            capability_id=contract.capability_id,
            contract_digest=contract.digest,
            semantic_profile_id=contract.semantic_profile_id,
            semantic_evidence_digest=evidence_digest,
            opaque_handle=handle,
        )
        self._routes[handle] = _BoundRoute(
            lease=lease,
            spec=spec,
            native_candidate=selected_native,
            native_handler=selected_handler,
            managed_implementations=tuple(managed_rows),
        )
        self.last_bind_audit = {
            "status": "bound",
            "preferred_route": "native" if selected_native else "managed",
            "native": native_audit,
            "managed_candidates": list(managed_ids),
            "managed_rejected": list(resolution.rejected) + managed_semantic_rejected,
        }
        return lease

    def _managed_step(
        self,
        implementation_id: str,
        implementation: ImplementationManifest,
        manifest: CapabilityManifest,
        request: Mapping[str, Any],
    ) -> StepSpec:
        payload = request.get("payload", request)
        instruction = payload.get("prompt", "") if isinstance(payload, Mapping) else ""
        if not isinstance(payload, Mapping):
            raise UnifiedCapabilityError(
                "managed capability payload must be an object",
                status="unified_managed_payload_invalid",
            )
        return StepSpec(
            id="unified-invoke",
            capability=implementation_id,
            capability_contract=manifest.contract,
            capability_manifest=manifest,
            implementation_manifests=(implementation,),
            instruction=str(instruction),
            input=dict(payload),
            acceptance=(AcceptanceRule(type="non_empty"),),
            max_attempts=1,
        )

    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        route = self._routes.get(lease.opaque_handle)
        if route is None or route.lease != lease:
            raise UnifiedCapabilityError("unknown or altered lease", status="unified_lease_invalid")

        failures: list[dict[str, str]] = []
        if route.native_candidate is not None and route.native_handler is not None:
            result = self.portable_verifier.verify(
                route.spec.contract.native_request,
                route.native_candidate,
                host_platform_id=self.host_platform_id,
                expected_nonce=self.expected_nonce,
            )
            if result.eligible:
                try:
                    output = route.native_handler(request)
                except Exception as exc:
                    failures.append({"route": "native", "status": type(exc).__name__})
                else:
                    self.invocation_audit.append({"route": "native", "status": "executed"})
                    return output
            else:
                failures.append({"route": "native", "status": "attestation_rejected"})

        manifest = route.spec.contract.managed_manifest
        for implementation_id, implementation, _authorization in route.managed_implementations:
            try:
                semantic_status = self._managed_semantic_status(
                    route.spec, implementation_id, implementation
                )
                if semantic_status is not None:
                    raise UnifiedCapabilityError(
                        "managed semantic authorization is no longer valid",
                        status=semantic_status,
                    )
                step = self._managed_step(implementation_id, implementation, manifest, request)
                output = self.managed_registry.execute(implementation_id, step, {}, [])
            except (CapabilityError, UnifiedCapabilityError, KeyError) as exc:
                failures.append({
                    "route": "managed",
                    "status": str(getattr(exc, "status", type(exc).__name__)),
                })
                continue
            self.invocation_audit.append({"route": "managed", "status": "executed"})
            return output

        self.invocation_audit.append({"route": "none", "status": "failed", "failures": failures})
        raise UnifiedCapabilityError(
            "all verified native and managed routes failed",
            status="unified_invoke_failed",
        )

    def invoke_consensus(
        self,
        lease: PortableCapabilityLease,
        request: Mapping[str, Any],
        min_witnesses: int,
        min_route_classes: int,
        fence_token: str,
    ) -> Mapping[str, Any]:
        """Execute every still-authorized route and admit one cross-class agreement group."""
        route = self._routes.get(lease.opaque_handle)
        if route is None or route.lease != lease:
            raise UnifiedCapabilityError("unknown or altered lease", status="unified_lease_invalid")

        successes: list[tuple[str, Any]] = []
        failures: list[dict[str, str]] = []
        attempted = 0
        if route.native_candidate is not None and route.native_handler is not None:
            result = self.portable_verifier.verify(
                route.spec.contract.native_request,
                route.native_candidate,
                host_platform_id=self.host_platform_id,
                expected_nonce=self.expected_nonce,
            )
            if result.eligible:
                attempted += 1
                try:
                    successes.append(("native", route.native_handler(request)))
                except Exception as exc:
                    failures.append({"route_class": "native", "status": type(exc).__name__})
            else:
                failures.append({"route_class": "native", "status": "attestation_rejected"})

        manifest = route.spec.contract.managed_manifest
        for implementation_id, implementation, _authorization in route.managed_implementations:
            if attempted >= 8:
                break
            semantic_status = self._managed_semantic_status(route.spec, implementation_id, implementation)
            if semantic_status is not None:
                failures.append({"route_class": "managed", "status": semantic_status})
                continue
            step = self._managed_step(implementation_id, implementation, manifest, request)
            attempted += 1
            try:
                output = self.managed_registry.execute(implementation_id, step, {}, [])
            except (CapabilityError, UnifiedCapabilityError, KeyError) as exc:
                failures.append({
                    "route_class": "managed",
                    "status": str(getattr(exc, "status", type(exc).__name__)),
                })
                continue
            successes.append(("managed", output))

        groups: dict[bytes, dict[str, Any]] = {}
        for route_class, output in successes:
            key = _canon(output)
            group = groups.setdefault(key, {"output": output, "route_classes": set(), "witness_count": 0})
            group["route_classes"].add(route_class)
            group["witness_count"] += 1
        eligible = [
            group for group in groups.values()
            if group["witness_count"] >= min_witnesses
            and len(group["route_classes"]) >= min_route_classes
        ]
        if len(eligible) != 1:
            status = "unified_consensus_disagreement" if len(groups) > 1 else "unified_consensus_insufficient"
            audit = {
                "status": status,
                "attempted_witnesses": attempted,
                "successful_witnesses": len(successes),
                "agreement_groups": len(groups),
                "failures": failures,
            }
            self.consensus_audit.append(audit)
            raise UnifiedCapabilityError(
                "verified routes did not produce the required cross-class consensus",
                status=status,
                attempted_witnesses=attempted,
            )

        agreed = eligible[0]
        witness_count = int(agreed["witness_count"])
        route_class_count = len(agreed["route_classes"])
        output = agreed["output"]
        agreement_digest = _sha({
            "request_digest": _sha(request),
            "output_digest": _sha(output),
            "witness_count": witness_count,
            "route_class_count": route_class_count,
        })
        self.consensus_audit.append({
            "status": "agreed",
            "attempted_witnesses": attempted,
            "witness_count": witness_count,
            "route_class_count": route_class_count,
            "agreement_digest": agreement_digest,
            "failures": failures,
        })
        return {
            "fence_token": fence_token,
            "output": output,
            "witness_count": witness_count,
            "route_class_count": route_class_count,
            "attempted_witnesses": attempted,
            "agreement_digest": agreement_digest,
        }
