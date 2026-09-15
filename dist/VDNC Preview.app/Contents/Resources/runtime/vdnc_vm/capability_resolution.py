from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .artifacts import ArtifactIntegrityError, ArtifactUnavailableError
from .publisher_trust import PublisherTrustError
from .release_freshness import ReleaseFreshnessError

if TYPE_CHECKING:  # pragma: no cover
    from .capabilities import CapabilityRegistry
    from .manifests import CapabilityManifest


class CapabilityResolutionError(RuntimeError):
    def __init__(self, message: str, *, status: str = "capability_resolution_failed") -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ResolutionCandidate:
    implementation_id: str
    state: str
    rank: int
    total_bytes: int
    implementation_manifest_sha256: str
    loader_id: str
    resource_profile_sha256: str | None = None
    resource_cost: tuple[int, int, int, int] = (0, 0, 0, 0)
    runtime_budget_profile_sha256: str | None = None


@dataclass(frozen=True)
class ResolutionResult:
    requested_capability_id: str
    capability_manifest_sha256: str
    candidates: tuple[ResolutionCandidate, ...]
    rejected: tuple[tuple[str, str], ...] = ()

    @property
    def implementation_ids(self) -> tuple[str, ...]:
        return tuple(item.implementation_id for item in self.candidates)


# Lower values are preferred. The policy intentionally uses only facts that are
# already protected by the existing content/trust boundaries.  Experiment 038
# does not accept unsigned quality/performance claims as resolver authority.
_STATE_RANK = {
    "cached_verified": 0,
    "cached_repairable": 1,
    "acquirable": 2,
}


def _candidate_state(registry: "CapabilityRegistry", name: str) -> tuple[str | None, str | None]:
    implementation = registry.implementation_manifests[name]
    saw_missing = False
    saw_corrupt = False
    for descriptor in implementation.artifacts:
        try:
            registry.artifacts.snapshot(descriptor)
        except ArtifactUnavailableError:
            saw_missing = True
            if not registry.artifact_acquirer.has_source(descriptor):
                return None, "artifact_unavailable"
        except ArtifactIntegrityError:
            saw_corrupt = True
            if not registry.artifact_acquirer.has_source(descriptor):
                return None, "artifact_integrity_failed"
    if saw_corrupt:
        return "cached_repairable", None
    if saw_missing:
        return "acquirable", None
    return "cached_verified", None


def _verify_authority(
    registry: "CapabilityRegistry",
    name: str,
    expected_manifest: "CapabilityManifest",
) -> str | None:
    implementation = registry.implementation_manifests[name]
    actual_manifest = registry.manifests.get(name)
    if actual_manifest is None or actual_manifest.digest != expected_manifest.digest:
        return "capability_manifest_mismatch"
    if implementation.capability_manifest_sha256 != expected_manifest.digest:
        return "implementation_capability_mismatch"
    if implementation.loader_id not in registry.artifact_loaders.loaders:
        return "artifact_loader_unavailable"

    if name in registry.publisher_enforced_implementations:
        chain = registry.publisher_chains.get(name)
        if chain is None:
            return "publisher_chain_missing"
        try:
            registry.publisher_trust.verify_chain(
                chain,
                capability_manifest_sha256=actual_manifest.digest,
                implementation_manifest_sha256=implementation.digest,
            )
        except PublisherTrustError as exc:
            return exc.status

    if name in registry.freshness_enforced_implementations:
        if name not in registry.publisher_enforced_implementations:
            return "publisher_release_policy_invalid"
        envelope = registry.release_authorizations.get(name)
        chain = registry.publisher_chains.get(name)
        release_scope = registry.release_scopes.get(name)
        if envelope is None:
            return "publisher_release_missing"
        if chain is None:
            return "publisher_chain_missing"
        if release_scope is None:
            return "publisher_release_policy_invalid"
        try:
            registry.publisher_trust.verify_release(
                envelope,
                expected_publisher_id=chain.capability.publisher_id,
                expected_release_scope=release_scope,
                expected_implementation_id=name,
                capability_manifest_sha256=actual_manifest.digest,
                implementation_manifest_sha256=implementation.digest,
            )
            registry.release_freshness.recover(registry.bundle_publications)
            registry.release_freshness.check(envelope)
        except (PublisherTrustError, ReleaseFreshnessError) as exc:
            return exc.status

    resource_required = (
        name in registry.resource_enforced_implementations
        or expected_manifest.capability_id in registry.resource_required_capabilities
    )
    if resource_required:
        resource_status, _resource_digest = registry.resource_status(name)
        if resource_status != "resource_compatible":
            return resource_status
    runtime_budget_required = (
        name in registry.runtime_budget_enforced_implementations
        or expected_manifest.capability_id in registry.runtime_budget_required_capabilities
    )
    if runtime_budget_required:
        budget_status, _budget_digest = registry.runtime_budget_status(name)
        if budget_status != "runtime_budget_compatible":
            return budget_status
    return None


def resolve_capability(
    registry: "CapabilityRegistry",
    requested_capability_id: str,
    expected_manifest: "CapabilityManifest",
) -> ResolutionResult:
    if expected_manifest.capability_id != requested_capability_id:
        raise CapabilityResolutionError(
            "requested capability id does not match capability manifest",
            status="capability_resolution_manifest_mismatch",
        )

    candidates: list[ResolutionCandidate] = []
    rejected: list[tuple[str, str]] = []
    for name in sorted(registry.implementation_manifests):
        actual_manifest = registry.manifests.get(name)
        if actual_manifest is None or actual_manifest.capability_id != requested_capability_id:
            continue
        if actual_manifest.digest != expected_manifest.digest:
            rejected.append((name, "capability_manifest_mismatch"))
            continue
        authority_failure = _verify_authority(registry, name, expected_manifest)
        if authority_failure is not None:
            rejected.append((name, authority_failure))
            continue
        state, unavailable_reason = _candidate_state(registry, name)
        if state is None:
            rejected.append((name, unavailable_reason or "artifact_unavailable"))
            continue
        implementation = registry.implementation_manifests[name]
        resource_profile = registry.resource_profiles.get(name)
        runtime_budget_profile = registry.runtime_budget_profiles.get(name)
        candidates.append(
            ResolutionCandidate(
                implementation_id=name,
                state=state,
                rank=_STATE_RANK[state],
                total_bytes=sum(item.size_bytes for item in implementation.artifacts),
                implementation_manifest_sha256=implementation.digest,
                loader_id=implementation.loader_id,
                resource_profile_sha256=(resource_profile.digest if resource_profile is not None else None),
                resource_cost=(resource_profile.resource_cost if resource_profile is not None else (0, 0, 0, 0)),
                runtime_budget_profile_sha256=(
                    runtime_budget_profile.digest if runtime_budget_profile is not None else None
                ),
            )
        )

    # Cache state remains the first-order policy from Experiment 038.  Within the
    # same verified/acquirable state, Experiment 039 prefers the compatible
    # implementation with the lower authenticated minimum resource footprint.
    candidates.sort(
        key=lambda item: (item.rank, item.resource_cost, item.total_bytes, item.implementation_id)
    )
    return ResolutionResult(
        requested_capability_id=requested_capability_id,
        capability_manifest_sha256=expected_manifest.digest,
        candidates=tuple(candidates),
        rejected=tuple(rejected),
    )
