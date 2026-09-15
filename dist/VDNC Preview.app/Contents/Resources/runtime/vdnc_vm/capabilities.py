from __future__ import annotations

import ast
import json
import operator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

from .backends import ModelBackend
from .artifacts import (
    ArtifactDescriptor,
    ArtifactError,
    ArtifactIntegrityError,
    ArtifactLoaderError,
    ArtifactLoaderRegistry,
    ArtifactStore,
    ArtifactUnavailableError,
    build_default_artifact_loader_registry,
)
from .implementation_manifests import ImplementationManifest, ImplementationManifestError
from .bundles import BundlePublicationRegistry, BundlePublicationError
from .publisher_trust import (
    PublisherTrustError,
    PublisherTrustStore,
    SignedDigestEnvelope,
    SignedManifestChain,
    SignedReleaseEnvelope,
)
from .release_freshness import (
    ReleaseFreshnessError,
    ReleaseFreshnessStore,
)
from .resource_profiles import (
    DeviceProfile,
    ResourceProfile,
    ResourceProfileError,
    detect_device_profile,
)
from .runtime_budgets import (
    ProcessRuntimeObserver,
    RuntimeBudgetError,
    RuntimeBudgetProfile,
    RuntimeMeasurement,
)
from .isolated_workers import (
    IsolatedWorkerError,
    IsolatedWorkerExecutor,
)
from .acquisition import (
    ArtifactAcquisitionIntegrityError,
    ArtifactChunkPlan,
    ArtifactAcquisitionInterruptedError,
    ArtifactSourceRegistry,
    ArtifactSourceUnavailableError,
    VerifiedArtifactAcquirer,
)
from .contracts import (
    COMPARISON_TEXT_CONTRACT,
    LITERAL_CONTRACT,
    MATH_CONTRACT,
    RECORDS_CONTRACT,
    RELATIONS_CONTRACT,
    TEMPLATE_CONTRACT,
    TEXT_MODEL_CONTRACT,
    CapabilityContract,
)
from .facts import FactError
from .schema import StepSpec
from .manifests import CapabilityManifest, ManifestError
from .verifier_profiles import (
    VerifierProfileRegistry,
    VerifierProfileError,
    VerifierPolicyError,
    VerifierExecutionError,
    VerifierUnavailableError,
    build_default_verifier_registry,
)
from .relations import assess_relations, render_comparison
from .schema_validation import (
    ExecutableSchemaRegistry,
    SchemaUnavailableError,
    SchemaValidationError,
    build_default_schema_registry,
)


CapabilityHandler = Callable[[StepSpec, dict[str, Any], list[str]], Any]


class CapabilityError(RuntimeError):
    pass


class CapabilitySchemaError(CapabilityError):
    def __init__(
        self,
        message: str,
        *,
        status: str,
        phase: str,
        schema_id: str,
        output: Any = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.phase = phase
        self.schema_id = schema_id
        self.output = output


class CapabilityVerifierError(CapabilityError):
    def __init__(self, message: str, *, status: str, output: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.output = output


class CapabilityArtifactError(CapabilityError):
    def __init__(self, message: str, *, status: str, output: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.output = output


@dataclass
class CapabilityRegistry:
    handlers: dict[str, CapabilityHandler] = field(default_factory=dict)
    contracts: dict[str, CapabilityContract] = field(default_factory=dict)
    manifests: dict[str, CapabilityManifest] = field(default_factory=dict)
    schemas: ExecutableSchemaRegistry = field(default_factory=build_default_schema_registry)
    verifiers: VerifierProfileRegistry = field(default_factory=build_default_verifier_registry)
    implementation_manifests: dict[str, ImplementationManifest] = field(default_factory=dict)
    artifacts: ArtifactStore = field(default_factory=ArtifactStore)
    artifact_loaders: ArtifactLoaderRegistry = field(default_factory=build_default_artifact_loader_registry)
    artifact_implementations: set[str] = field(default_factory=set)
    artifact_sources: ArtifactSourceRegistry = field(default_factory=ArtifactSourceRegistry)
    artifact_acquirer: VerifiedArtifactAcquirer = field(init=False)
    bundle_publications: BundlePublicationRegistry = field(default_factory=BundlePublicationRegistry)
    publisher_trust: PublisherTrustStore = field(default_factory=PublisherTrustStore)
    publisher_chains: dict[str, SignedManifestChain] = field(default_factory=dict)
    publisher_enforced_implementations: set[str] = field(default_factory=set)
    release_authorizations: dict[str, SignedReleaseEnvelope] = field(default_factory=dict)
    release_scopes: dict[str, str] = field(default_factory=dict)
    freshness_enforced_implementations: set[str] = field(default_factory=set)
    release_freshness: ReleaseFreshnessStore = field(default_factory=ReleaseFreshnessStore)
    resource_profiles: dict[str, ResourceProfile] = field(default_factory=dict)
    resource_profile_signatures: dict[str, SignedDigestEnvelope] = field(default_factory=dict)
    resource_enforced_implementations: set[str] = field(default_factory=set)
    resource_required_capabilities: set[str] = field(default_factory=set)
    device_profile: DeviceProfile = field(default_factory=detect_device_profile)
    device_profile_provider: Callable[[], DeviceProfile] | None = field(
        default=detect_device_profile, repr=False
    )
    runtime_budget_profiles: dict[str, RuntimeBudgetProfile] = field(default_factory=dict)
    runtime_budget_signatures: dict[str, SignedDigestEnvelope] = field(default_factory=dict)
    runtime_budget_enforced_implementations: set[str] = field(default_factory=set)
    runtime_budget_required_capabilities: set[str] = field(default_factory=set)
    runtime_observer: Any = field(default_factory=ProcessRuntimeObserver, repr=False)
    last_runtime_measurements: dict[str, RuntimeMeasurement] = field(default_factory=dict)
    isolated_worker_enforced_implementations: set[str] = field(default_factory=set)
    isolated_worker_required_capabilities: set[str] = field(default_factory=set)
    confined_worker_enforced_implementations: set[str] = field(default_factory=set)
    confined_worker_required_capabilities: set[str] = field(default_factory=set)
    native_sandbox_enforced_implementations: set[str] = field(default_factory=set)
    native_sandbox_required_capabilities: set[str] = field(default_factory=set)
    cache_attestation_enforced_implementations: set[str] = field(default_factory=set)
    cache_attestation_required_capabilities: set[str] = field(default_factory=set)
    isolated_worker_executor: Any = field(default_factory=IsolatedWorkerExecutor, repr=False)
    last_isolated_worker_results: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.artifact_acquirer = VerifiedArtifactAcquirer(self.artifacts, self.artifact_sources)

    def require_publisher_chain(
        self, name: str, chain: SignedManifestChain
    ) -> None:
        """Require a trusted signed capability→implementation chain at execution time.

        The chain is intentionally stored separately from the manifests themselves.
        Attaching it does not grant trust: every execution re-verifies both detached
        Ed25519 signatures against the current PublisherTrustStore, so key revocation
        also applies to already cached/active implementations.
        """
        if name not in self.implementation_manifests:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        self.publisher_chains[name] = chain
        self.publisher_enforced_implementations.add(name)

    def clear_publisher_chain(self, name: str) -> None:
        self.publisher_chains.pop(name, None)
        self.publisher_enforced_implementations.add(name)

    def require_release_authorization(
        self, name: str, envelope: SignedReleaseEnvelope, *, release_scope: str
    ) -> None:
        """Require a signed monotonic release authorization at execution time.

        Experiment 034 keeps freshness separate from Experiment 033 identity: the
        ordinary manifest signatures answer *who authorized this exact content*;
        this envelope additionally answers *which monotonic release epoch is allowed*
        for a stable release scope. Every execution rechecks the persisted floor.
        """
        if name not in self.implementation_manifests:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        if name not in self.publisher_enforced_implementations:
            raise CapabilityError(
                f"capability {name!r} must require a publisher chain before freshness enforcement"
            )
        if envelope.implementation_id != name:
            raise CapabilityError("release authorization implementation_id mismatch")
        if envelope.release_scope != release_scope:
            raise CapabilityError("release authorization scope mismatch")
        for other_name, other_scope in self.release_scopes.items():
            if other_name != name and other_scope == release_scope:
                raise CapabilityError(
                    f"release scope {release_scope!r} is already bound to {other_name!r}"
                )
        self.release_authorizations[name] = envelope
        self.release_scopes[name] = release_scope
        self.freshness_enforced_implementations.add(name)

    def clear_release_authorization(self, name: str) -> None:
        self.release_authorizations.pop(name, None)
        self.freshness_enforced_implementations.add(name)

    def require_resource_profiles_for_capability(self, capability_id: str) -> None:
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise CapabilityError("resource-aware capability id must be a non-empty string")
        self.resource_required_capabilities.add(capability_id)

    def require_resource_profile(
        self, name: str, profile: ResourceProfile, signature: SignedDigestEnvelope
    ) -> None:
        """Bind signed minimum device requirements to one concrete implementation.

        Experiment 039 treats resource metadata as execution-authority input.  The
        profile is therefore bound to the exact Implementation Manifest digest and
        must be signed by the same publisher namespace that authorized the
        implementation.  Verification is repeated during resolution and execution.
        """
        implementation = self.implementation_manifests.get(name)
        if implementation is None:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        try:
            profile.assert_implementation_binding(implementation.digest)
        except ResourceProfileError as exc:
            raise CapabilityError(str(exc)) from exc
        if name not in self.publisher_enforced_implementations:
            raise CapabilityError(
                f"capability {name!r} must require a publisher chain before resource enforcement"
            )
        if name not in self.freshness_enforced_implementations:
            raise CapabilityError(
                f"capability {name!r} must require release freshness before resource enforcement"
            )
        release = self.release_authorizations.get(name)
        if release is None or profile.release_epoch != release.release_epoch:
            raise CapabilityError(
                "resource profile release_epoch must equal the current signed release epoch"
            )
        self.resource_profiles[name] = profile
        self.resource_profile_signatures[name] = signature
        self.resource_enforced_implementations.add(name)

    def clear_resource_profile(self, name: str) -> None:
        self.resource_profiles.pop(name, None)
        self.resource_profile_signatures.pop(name, None)
        self.resource_enforced_implementations.add(name)

    def set_device_profile(self, profile: DeviceProfile) -> None:
        # Fixed profiles are useful for deterministic tests and embedders that own
        # the platform telemetry loop.  Setting one disables automatic re-probing.
        self.device_profile = profile
        self.device_profile_provider = None

    def set_device_profile_provider(self, provider: Callable[[], DeviceProfile]) -> None:
        if not callable(provider):
            raise CapabilityError("device profile provider must be callable")
        self.device_profile_provider = provider

    def current_device_profile(self) -> DeviceProfile:
        if self.device_profile_provider is not None:
            self.device_profile = self.device_profile_provider()
        return self.device_profile

    def resource_status(self, name: str) -> tuple[str, str | None]:
        implementation = self.implementation_manifests.get(name)
        if implementation is None:
            return "implementation_manifest_missing", None
        actual_manifest = self.manifests.get(name)
        if actual_manifest is None:
            return "capability_manifest_mismatch", None
        required = (
            name in self.resource_enforced_implementations
            or actual_manifest.capability_id in self.resource_required_capabilities
        )
        if not required:
            return "resource_unchecked", None
        profile = self.resource_profiles.get(name)
        signature = self.resource_profile_signatures.get(name)
        if profile is None or signature is None:
            return "resource_profile_missing", None
        try:
            profile.assert_implementation_binding(implementation.digest)
        except ResourceProfileError as exc:
            return exc.status, profile.digest
        chain = self.publisher_chains.get(name)
        if chain is None:
            return "publisher_chain_missing", profile.digest
        release = self.release_authorizations.get(name)
        if release is None:
            return "publisher_release_missing", profile.digest
        if profile.release_epoch != release.release_epoch:
            return "resource_profile_release_mismatch", profile.digest
        if signature.publisher_id != chain.implementation.publisher_id:
            return "resource_profile_publisher_mismatch", profile.digest
        try:
            self.publisher_trust.verify(
                signature, expected_type="resource_profile", expected_sha256=profile.digest
            )
        except PublisherTrustError as exc:
            return exc.status, profile.digest
        incompatibility = profile.compatibility_status(self.current_device_profile())
        if incompatibility is not None:
            return incompatibility, profile.digest
        return "resource_compatible", profile.digest

    def require_runtime_budgets_for_capability(self, capability_id: str) -> None:
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise CapabilityError("runtime-budget capability id must be a non-empty string")
        self.runtime_budget_required_capabilities.add(capability_id)

    def require_runtime_budget_profile(
        self, name: str, profile: RuntimeBudgetProfile, signature: SignedDigestEnvelope
    ) -> None:
        """Bind a signed maximum measured execution envelope to one implementation."""
        implementation = self.implementation_manifests.get(name)
        if implementation is None:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        try:
            profile.assert_implementation_binding(implementation.digest)
        except RuntimeBudgetError as exc:
            raise CapabilityError(str(exc)) from exc
        if name not in self.publisher_enforced_implementations:
            raise CapabilityError(
                f"capability {name!r} must require a publisher chain before runtime-budget enforcement"
            )
        if name not in self.freshness_enforced_implementations:
            raise CapabilityError(
                f"capability {name!r} must require release freshness before runtime-budget enforcement"
            )
        release = self.release_authorizations.get(name)
        if release is None or profile.release_epoch != release.release_epoch:
            raise CapabilityError(
                "runtime budget release_epoch must equal the current signed release epoch"
            )
        self.runtime_budget_profiles[name] = profile
        self.runtime_budget_signatures[name] = signature
        self.runtime_budget_enforced_implementations.add(name)

    def clear_runtime_budget_profile(self, name: str) -> None:
        self.runtime_budget_profiles.pop(name, None)
        self.runtime_budget_signatures.pop(name, None)
        self.runtime_budget_enforced_implementations.add(name)

    def set_runtime_observer(self, observer: Any) -> None:
        if not hasattr(observer, "measure") or not callable(observer.measure):
            raise CapabilityError("runtime observer must expose a callable measure(operation)")
        self.runtime_observer = observer

    def runtime_budget_status(self, name: str) -> tuple[str, str | None]:
        implementation = self.implementation_manifests.get(name)
        if implementation is None:
            return "implementation_manifest_missing", None
        actual_manifest = self.manifests.get(name)
        if actual_manifest is None:
            return "capability_manifest_mismatch", None
        required = (
            name in self.runtime_budget_enforced_implementations
            or actual_manifest.capability_id in self.runtime_budget_required_capabilities
        )
        if not required:
            return "runtime_budget_unchecked", None
        profile = self.runtime_budget_profiles.get(name)
        signature = self.runtime_budget_signatures.get(name)
        if profile is None or signature is None:
            return "runtime_budget_profile_missing", None
        try:
            profile.assert_implementation_binding(implementation.digest)
        except RuntimeBudgetError as exc:
            return exc.status, profile.digest
        chain = self.publisher_chains.get(name)
        if chain is None:
            return "publisher_chain_missing", profile.digest
        release = self.release_authorizations.get(name)
        if release is None:
            return "publisher_release_missing", profile.digest
        if profile.release_epoch != release.release_epoch:
            return "runtime_budget_release_mismatch", profile.digest
        if signature.publisher_id != chain.implementation.publisher_id:
            return "runtime_budget_publisher_mismatch", profile.digest
        try:
            self.publisher_trust.verify(
                signature, expected_type="runtime_budget_profile", expected_sha256=profile.digest
            )
        except PublisherTrustError as exc:
            return exc.status, profile.digest
        return "runtime_budget_compatible", profile.digest

    def require_isolated_workers_for_capability(self, capability_id: str) -> None:
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise CapabilityError("isolated-worker capability id must be a non-empty string")
        self.isolated_worker_required_capabilities.add(capability_id)

    def require_isolated_worker(self, name: str) -> None:
        if name not in self.implementation_manifests:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        self.isolated_worker_enforced_implementations.add(name)

    def require_confined_workers_for_capability(self, capability_id: str) -> None:
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise CapabilityError("confined-worker capability id must be a non-empty string")
        self.confined_worker_required_capabilities.add(capability_id)
        self.isolated_worker_required_capabilities.add(capability_id)

    def require_confined_worker(self, name: str) -> None:
        if name not in self.implementation_manifests:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        self.confined_worker_enforced_implementations.add(name)
        self.isolated_worker_enforced_implementations.add(name)

    def require_native_sandbox_for_capability(self, capability_id: str) -> None:
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise CapabilityError("native-sandbox capability id must be a non-empty string")
        self.native_sandbox_required_capabilities.add(capability_id)
        self.confined_worker_required_capabilities.add(capability_id)
        self.isolated_worker_required_capabilities.add(capability_id)

    def require_native_sandbox(self, name: str) -> None:
        if name not in self.implementation_manifests:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        self.native_sandbox_enforced_implementations.add(name)
        self.confined_worker_enforced_implementations.add(name)
        self.isolated_worker_enforced_implementations.add(name)

    def require_cache_attestation_for_capability(self, capability_id: str) -> None:
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise CapabilityError("cache-attestation capability id must be a non-empty string")
        self.cache_attestation_required_capabilities.add(capability_id)
        self.native_sandbox_required_capabilities.add(capability_id)
        self.confined_worker_required_capabilities.add(capability_id)
        self.isolated_worker_required_capabilities.add(capability_id)

    def require_cache_attestation(self, name: str) -> None:
        if name not in self.implementation_manifests:
            raise CapabilityError(f"capability {name!r} has no implementation manifest")
        self.cache_attestation_enforced_implementations.add(name)
        self.native_sandbox_enforced_implementations.add(name)
        self.confined_worker_enforced_implementations.add(name)
        self.isolated_worker_enforced_implementations.add(name)

    def register_artifact_source_bytes(
        self,
        descriptor: ArtifactDescriptor,
        source_id: str,
        payload: bytes,
        *,
        chunk_size: int = 64 * 1024,
    ) -> None:
        self.artifact_sources.register_bytes(source_id, payload, chunk_size=chunk_size)
        self.artifact_acquirer.bind(descriptor, source_id)

    def register_artifact_source_stream(
        self,
        descriptor: ArtifactDescriptor,
        source_id: str,
        factory: Callable[[], Any],
    ) -> None:
        self.artifact_sources.register(source_id, factory)
        self.artifact_acquirer.bind(descriptor, source_id)

    def register_resumable_artifact_source_bytes(
        self,
        descriptor: ArtifactDescriptor,
        plan: ArtifactChunkPlan,
        source_id: str,
        payload: bytes,
        *,
        transport_chunk_size: int = 64 * 1024,
    ) -> None:
        self.artifact_sources.register_bytes(
            source_id, payload, chunk_size=transport_chunk_size
        )
        self.artifact_acquirer.bind_resumable(descriptor, source_id, plan)

    def register_resumable_artifact_source_range(
        self,
        descriptor: ArtifactDescriptor,
        plan: ArtifactChunkPlan,
        source_id: str,
        factory: Callable[[int], Any],
    ) -> None:
        self.artifact_sources.register_range(source_id, factory)
        self.artifact_acquirer.bind_resumable(descriptor, source_id, plan)

    def register(
        self,
        name: str,
        handler: CapabilityHandler,
        contract: CapabilityContract | None = None,
        *,
        capability_id: str | None = None,
    ) -> None:
        if self.is_installed(name):
            raise CapabilityError(f"capability {name!r} is already registered")
        self.handlers[name] = handler
        if contract is not None:
            self.contracts[name] = contract
            try:
                self.manifests[name] = CapabilityManifest.from_contract(
                    capability_id or name, contract, self.schemas, self.verifiers
                )
            except ManifestError:
                # Preserve experiment-022 compatibility for an installed contract
                # whose executable schema is intentionally unavailable. A
                # manifest-bound step will still fail closed as manifest_missing.
                pass


    def is_installed(self, name: str) -> bool:
        return name in self.handlers or name in self.artifact_implementations

    def register_declared_artifact_bundle_implementation(
        self,
        name: str,
        *,
        artifacts: list[ArtifactDescriptor],
        loader_id: str,
        contract: CapabilityContract,
        capability_id: str,
    ) -> ImplementationManifest:
        """Register a manifest-bound implementation without preinstalling bytes.

        Experiment 035 uses this path to model the product behavior we actually
        want: the application knows the exact signed/content-bound descriptors,
        but the user's cache may be empty.  Acquisition is therefore a runtime
        responsibility rather than a registration side effect.
        """
        if self.is_installed(name):
            raise CapabilityError(f"capability {name!r} is already registered")
        if loader_id not in self.artifact_loaders.loaders:
            raise CapabilityError(f"artifact loader {loader_id!r} is not installed")
        if not isinstance(artifacts, list) or not artifacts:
            raise CapabilityError("declared artifact implementation requires at least one descriptor")
        if not all(isinstance(item, ArtifactDescriptor) for item in artifacts):
            raise CapabilityError("declared artifacts must be ArtifactDescriptor values")
        identifiers = [item.artifact_id for item in artifacts]
        if len(set(identifiers)) != len(identifiers):
            raise CapabilityError("declared artifacts contain duplicate artifact_id values")
        try:
            manifest = CapabilityManifest.from_contract(
                capability_id, contract, self.schemas, self.verifiers
            )
            implementation = ImplementationManifest.from_dict({
                "implementation_manifest_version": "1",
                "implementation_id": name,
                "capability_manifest_sha256": manifest.digest,
                "loader_id": loader_id,
                "artifacts": [item.as_dict() for item in artifacts],
            })
        except (ManifestError, ImplementationManifestError, ValueError) as exc:
            raise CapabilityError(str(exc)) from exc
        self.contracts[name] = contract
        self.manifests[name] = manifest
        self.implementation_manifests[name] = implementation
        self.artifact_implementations.add(name)
        return implementation

    def register_artifact_implementation(
        self,
        name: str,
        *,
        artifact_id: str,
        payload: bytes,
        loader_id: str,
        contract: CapabilityContract,
        capability_id: str,
        role: str = "program",
        media_type: str = "application/vnd.vdnc.executable+json",
    ) -> ImplementationManifest:
        """Register a concrete implementation whose verified bytes drive execution."""
        if self.is_installed(name):
            raise CapabilityError(f"capability {name!r} is already registered")
        if loader_id not in self.artifact_loaders.loaders:
            raise CapabilityError(f"artifact loader {loader_id!r} is not installed")
        try:
            manifest = CapabilityManifest.from_contract(
                capability_id, contract, self.schemas, self.verifiers
            )
            descriptor = ArtifactDescriptor.from_bytes(
                artifact_id, payload, role=role, media_type=media_type
            )
            implementation = ImplementationManifest(
                implementation_id=name,
                capability_manifest_sha256=manifest.digest,
                loader_id=loader_id,
                artifacts=(descriptor,),
            )
            self.artifacts.install(descriptor, payload)
        except (ManifestError, ImplementationManifestError, ValueError) as exc:
            raise CapabilityError(str(exc)) from exc
        self.contracts[name] = contract
        self.manifests[name] = manifest
        self.implementation_manifests[name] = implementation
        self.artifact_implementations.add(name)
        return implementation

    def register_artifact_bundle_implementation(
        self,
        name: str,
        *,
        artifacts: list[tuple[str, bytes, str, str]],
        loader_id: str,
        contract: CapabilityContract,
        capability_id: str,
    ) -> ImplementationManifest:
        """Register a concrete implementation backed by multiple exact artifacts.

        Each tuple is ``(artifact_id, payload, role, media_type)``. The resulting
        ImplementationManifest already binds the exact combination; Experiment 032
        adds atomic *generation publication* on top of those content identities.
        """
        if self.is_installed(name):
            raise CapabilityError(f"capability {name!r} is already registered")
        if loader_id not in self.artifact_loaders.loaders:
            raise CapabilityError(f"artifact loader {loader_id!r} is not installed")
        if not isinstance(artifacts, list) or len(artifacts) < 2:
            raise CapabilityError("artifact bundle requires at least two artifacts")
        try:
            manifest = CapabilityManifest.from_contract(
                capability_id, contract, self.schemas, self.verifiers
            )
            descriptors = []
            payload_by_id: dict[str, bytes] = {}
            for artifact_id, payload, role, media_type in artifacts:
                descriptor = ArtifactDescriptor.from_bytes(
                    artifact_id, payload, role=role, media_type=media_type
                )
                descriptors.append(descriptor); payload_by_id[artifact_id] = payload
            implementation = ImplementationManifest(
                implementation_id=name,
                capability_manifest_sha256=manifest.digest,
                loader_id=loader_id,
                artifacts=tuple(sorted(descriptors, key=lambda item: item.artifact_id)),
            )
            for descriptor in implementation.artifacts:
                self.artifacts.install(descriptor, payload_by_id[descriptor.artifact_id])
        except (ManifestError, ImplementationManifestError, ValueError, ArtifactIntegrityError) as exc:
            raise CapabilityError(str(exc)) from exc
        self.contracts[name] = contract
        self.manifests[name] = manifest
        self.implementation_manifests[name] = implementation
        self.artifact_implementations.add(name)
        return implementation

    def execute(
        self,
        capability: str,
        step: StepSpec,
        context: dict[str, Any],
        feedback: list[str],
    ) -> Any:
        if not self.is_installed(capability):
            raise CapabilityError(f"capability {capability!r} is not installed")
        expected = step.capability_contract
        expected_manifest = step.capability_manifest
        expected_implementation = step.implementation_manifest_for(capability)
        actual_implementation = self.implementation_manifests.get(capability)
        artifact_snapshots = None
        release_authorization = None

        if expected_implementation is not None:
            if actual_implementation is None:
                raise CapabilityArtifactError(
                    f"capability {capability!r} has no implementation manifest",
                    status="implementation_manifest_missing",
                )
            if actual_implementation.digest != expected_implementation.digest:
                raise CapabilityArtifactError(
                    f"capability {capability!r} implementation manifest mismatch: "
                    f"expected {expected_implementation.digest}, got {actual_implementation.digest}",
                    status="implementation_manifest_mismatch",
                )
            actual_capability_manifest = self.manifests.get(capability)
            if actual_capability_manifest is None:
                raise CapabilityArtifactError(
                    f"capability {capability!r} has no capability manifest for implementation binding",
                    status="implementation_capability_mismatch",
                )
            try:
                actual_implementation.assert_capability_binding(actual_capability_manifest.digest)
            except ImplementationManifestError as exc:
                raise CapabilityArtifactError(
                    str(exc), status="implementation_capability_mismatch"
                ) from exc
            if expected_manifest is not None and (
                actual_implementation.capability_manifest_sha256 != expected_manifest.digest
            ):
                raise CapabilityArtifactError(
                    f"capability {capability!r} implementation is bound to an unexpected capability manifest",
                    status="implementation_capability_mismatch",
                )
            # Experiment 033: content identity alone does not answer who was
            # authorized to publish it. For publisher-enforced implementations,
            # verify the detached Ed25519 chain before touching acquisition, bundle
            # publication, or any artifact loader. This check is deliberately
            # repeated on every execution so revocation also affects cached bundles.
            if capability in self.publisher_enforced_implementations:
                chain = self.publisher_chains.get(capability)
                if chain is None:
                    raise CapabilityArtifactError(
                        f"capability {capability!r} requires a signed publisher chain",
                        status="publisher_chain_missing",
                    )
                try:
                    self.publisher_trust.verify_chain(
                        chain,
                        capability_manifest_sha256=actual_capability_manifest.digest,
                        implementation_manifest_sha256=actual_implementation.digest,
                    )
                except PublisherTrustError as exc:
                    raise CapabilityArtifactError(
                        str(exc), status=exc.status
                    ) from exc
            # Experiment 034: a valid signature can still be a replay of an older,
            # once-authorized release. Freshness-enforced implementations therefore
            # require a second signed release envelope plus a monotonic local floor.
            # Recovery runs before every freshness check so a process crash after the
            # bundle pointer switched but before the floor was committed cannot reopen
            # the rollback window.
            if capability in self.freshness_enforced_implementations:
                if capability not in self.publisher_enforced_implementations:
                    raise CapabilityArtifactError(
                        "freshness enforcement requires publisher identity enforcement",
                        status="publisher_release_policy_invalid",
                    )
                release_authorization = self.release_authorizations.get(capability)
                if release_authorization is None:
                    raise CapabilityArtifactError(
                        f"capability {capability!r} requires a signed release authorization",
                        status="publisher_release_missing",
                    )
                chain = self.publisher_chains.get(capability)
                if chain is None:
                    raise CapabilityArtifactError(
                        f"capability {capability!r} requires a signed publisher chain",
                        status="publisher_chain_missing",
                    )
                release_scope = self.release_scopes.get(capability)
                if release_scope is None:
                    raise CapabilityArtifactError(
                        "freshness release scope is unavailable",
                        status="publisher_release_policy_invalid",
                    )
                try:
                    self.publisher_trust.verify_release(
                        release_authorization,
                        expected_publisher_id=chain.capability.publisher_id,
                        expected_release_scope=release_scope,
                        expected_implementation_id=capability,
                        capability_manifest_sha256=actual_capability_manifest.digest,
                        implementation_manifest_sha256=actual_implementation.digest,
                    )
                    self.release_freshness.recover(self.bundle_publications)
                    self.release_freshness.check(release_authorization)
                except (PublisherTrustError, ReleaseFreshnessError) as exc:
                    raise CapabilityArtifactError(
                        str(exc), status=exc.status
                    ) from exc
            # Experiment 039: resolver admission is not sufficient because local
            # resources can change after discovery (for example free disk can be
            # consumed by another process). Re-verify the signed, implementation-
            # bound Resource Profile immediately before acquisition/loader use.
            actual_capability_id = actual_capability_manifest.capability_id
            if (
                capability in self.resource_enforced_implementations
                or actual_capability_id in self.resource_required_capabilities
            ):
                resource_status, _resource_digest = self.resource_status(capability)
                if resource_status != "resource_compatible":
                    raise CapabilityArtifactError(
                        f"capability {capability!r} resource boundary failed: {resource_status}",
                        status=resource_status,
                    )
            runtime_budget_required = (
                capability in self.runtime_budget_enforced_implementations
                or actual_capability_id in self.runtime_budget_required_capabilities
            )
            isolated_required_pre = (
                capability in self.isolated_worker_enforced_implementations
                or actual_capability_id in self.isolated_worker_required_capabilities
            )
            confined_required_pre = (
                capability in self.confined_worker_enforced_implementations
                or actual_capability_id in self.confined_worker_required_capabilities
            )
            native_sandbox_required_pre = (
                capability in self.native_sandbox_enforced_implementations
                or actual_capability_id in self.native_sandbox_required_capabilities
            )
            cache_attestation_required_pre = (
                capability in self.cache_attestation_enforced_implementations
                or actual_capability_id in self.cache_attestation_required_capabilities
            )
            if native_sandbox_required_pre and not confined_required_pre:
                raise CapabilityArtifactError(
                    "native OS sandbox requires confined isolated worker execution",
                    status="platform_sandbox_policy_invalid",
                )
            if cache_attestation_required_pre and not native_sandbox_required_pre:
                raise CapabilityArtifactError(
                    "cache attestation fast path requires native OS sandbox execution",
                    status="cache_attestation_policy_invalid",
                )
            if confined_required_pre and not isolated_required_pre:
                raise CapabilityArtifactError(
                    "confined worker policy requires isolated worker execution",
                    status="isolated_worker_policy_invalid",
                )
            if confined_required_pre and not callable(getattr(self.artifacts, "file_snapshot", None)):
                raise CapabilityArtifactError(
                    "confined zero-copy worker requires a persistent file-backed artifact store",
                    status="isolated_worker_zero_copy_unavailable",
                )
            if cache_attestation_required_pre:
                if not callable(getattr(self.artifacts, "attested_file_snapshot", None)) or getattr(self.artifacts, "cache_attestations", None) is None:
                    raise CapabilityArtifactError(
                        "cache-attested worker requires an attestation-enabled persistent store",
                        status="cache_attestation_unavailable",
                    )
            if runtime_budget_required:
                budget_status, _budget_digest = self.runtime_budget_status(capability)
                if budget_status != "runtime_budget_compatible":
                    raise CapabilityArtifactError(
                        f"capability {capability!r} runtime budget boundary failed: {budget_status}",
                        status=budget_status,
                    )
            if actual_implementation.loader_id not in self.artifact_loaders.loaders:
                raise CapabilityArtifactError(
                    f"artifact loader {actual_implementation.loader_id!r} is not installed",
                    status="artifact_loader_unavailable",
                )
            # Experiment 032: artifact bytes may enter the content-addressed cache
            # independently, but an implementation generation becomes execution-visible
            # only through one bundle publication boundary after *all* descriptors have
            # verified. The bundle lease serializes generation switches for the same
            # implementation id while preserving per-artifact 031 single-flight.
            try:
                bundle_hold = self.bundle_publications.hold(actual_implementation)
            except Exception as exc:
                raise CapabilityArtifactError(
                    str(exc), status="bundle_publication_failed"
                ) from exc
            try:
                with bundle_hold:
                    already_active = self.bundle_publications.is_active(actual_implementation)
                    snapshots = []
                    for descriptor in actual_implementation.artifacts:
                        try:
                            if cache_attestation_required_pre:
                                snapshot = self.artifacts.attested_file_snapshot(descriptor)
                            elif confined_required_pre:
                                snapshot = self.artifacts.file_snapshot(descriptor)
                            else:
                                snapshot = self.artifacts.snapshot(descriptor)
                        except (ArtifactUnavailableError, ArtifactIntegrityError) as local_exc:
                            if not self.artifact_acquirer.has_source(descriptor):
                                status = (
                                    "artifact_unavailable"
                                    if isinstance(local_exc, ArtifactUnavailableError)
                                    else "artifact_integrity_failed"
                                )
                                raise CapabilityArtifactError(str(local_exc), status=status) from local_exc
                            try:
                                # Missing or corrupted committed state is repaired only through
                                # staging + full descriptor verification + atomic publication.
                                acquired = self.artifact_acquirer.acquire(descriptor)
                                snapshot = (
                                    self.artifacts.attested_file_snapshot(descriptor)
                                    if cache_attestation_required_pre
                                    else (self.artifacts.file_snapshot(descriptor) if confined_required_pre else acquired)
                                )
                            except ArtifactSourceUnavailableError as exc:
                                raise CapabilityArtifactError(
                                    str(exc), status="artifact_source_unavailable"
                                ) from exc
                            except ArtifactAcquisitionInterruptedError as exc:
                                raise CapabilityArtifactError(
                                    str(exc), status="artifact_acquisition_interrupted"
                                ) from exc
                            except ArtifactAcquisitionIntegrityError as exc:
                                raise CapabilityArtifactError(
                                    str(exc), status="artifact_acquisition_integrity_failed"
                                ) from exc
                        snapshots.append(snapshot)
                    # Publication is intentionally after the complete verified snapshot set.
                    # A failure on artifact N may leave reusable content in the cache, but
                    # cannot switch the active implementation generation. Experiment 034
                    # journals the signed release before switching the generation and only
                    # commits the monotonic floor after the complete generation is active.
                    if release_authorization is not None:
                        try:
                            self.release_freshness.begin(release_authorization)
                        except ReleaseFreshnessError as exc:
                            raise CapabilityArtifactError(str(exc), status=exc.status) from exc
                    if not already_active:
                        self.bundle_publications.publish(actual_implementation)
                    if release_authorization is not None:
                        try:
                            self.release_freshness.commit(release_authorization)
                        except ReleaseFreshnessError as exc:
                            raise CapabilityArtifactError(str(exc), status=exc.status) from exc
                    artifact_snapshots = tuple(snapshots)
            except BundlePublicationError as exc:
                raise CapabilityArtifactError(
                    str(exc), status="bundle_publication_failed"
                ) from exc
        elif capability in self.artifact_implementations:
            raise CapabilityArtifactError(
                f"artifact-backed capability {capability!r} requires an expected implementation manifest",
                status="implementation_manifest_required",
            )
        if expected_manifest is not None:
            actual_manifest = self.manifests.get(capability)
            if actual_manifest is None:
                raise CapabilityError(
                    f"capability {capability!r} has no content-bound capability manifest"
                )
            if actual_manifest.digest != expected_manifest.digest:
                raise CapabilityError(
                    f"capability {capability!r} manifest mismatch: "
                    f"expected {expected_manifest.digest}, got {actual_manifest.digest}"
                )
            try:
                actual_manifest.assert_schema_binding(self.schemas)
            except (ManifestError, SchemaUnavailableError) as exc:
                raise CapabilityError(
                    f"capability {capability!r} manifest no longer matches installed schemas: {exc}"
                ) from exc
            try:
                actual_verifier_digest = self.verifiers.digest(
                    actual_manifest.contract.verifier_profile
                )
            except VerifierUnavailableError as exc:
                raise CapabilityVerifierError(
                    str(exc), status="verifier_unavailable"
                ) from exc
            if actual_verifier_digest != actual_manifest.verifier_profile_sha256:
                raise CapabilityVerifierError(
                    f"capability {capability!r} verifier profile binding mismatch: "
                    f"expected {actual_manifest.verifier_profile_sha256}, "
                    f"got {actual_verifier_digest}",
                    status="verifier_binding_mismatch",
                )

        if expected is not None:
            actual = self.contracts.get(capability)
            if actual is None:
                raise CapabilityError(
                    f"capability {capability!r} has no verifiable contract descriptor"
                )
            if actual.fingerprint != expected.fingerprint:
                raise CapabilityError(
                    f"capability {capability!r} contract mismatch: "
                    f"expected {expected.fingerprint}, got {actual.fingerprint}"
                )
            try:
                self.verifiers.validate_rules(actual.verifier_profile, step.acceptance)
            except VerifierUnavailableError as exc:
                raise CapabilityVerifierError(
                    str(exc), status="verifier_unavailable"
                ) from exc
            except VerifierPolicyError as exc:
                raise CapabilityVerifierError(
                    str(exc), status="verifier_policy_failed"
                ) from exc
            invocation = {
                "instruction": step.instruction,
                "input": step.input,
                "context": context,
                "feedback": feedback,
            }
            self._validate_schema(expected.input_schema, invocation, "input")

        if artifact_snapshots is not None and actual_implementation is not None:
            runtime_budget_required = (
                capability in self.runtime_budget_enforced_implementations
                or self.manifests[capability].capability_id in self.runtime_budget_required_capabilities
            )
            try:
                isolated_required = (
                    capability in self.isolated_worker_enforced_implementations
                    or self.manifests[capability].capability_id in self.isolated_worker_required_capabilities
                )
                confined_required = (
                    capability in self.confined_worker_enforced_implementations
                    or self.manifests[capability].capability_id in self.confined_worker_required_capabilities
                )
                native_sandbox_required = (
                    capability in self.native_sandbox_enforced_implementations
                    or self.manifests[capability].capability_id in self.native_sandbox_required_capabilities
                )
                if isolated_required:
                    if not runtime_budget_required:
                        raise RuntimeBudgetError(
                            "isolated worker enforcement requires a signed runtime budget",
                            status="isolated_worker_policy_invalid",
                        )
                    budget = self.runtime_budget_profiles.get(capability)
                    if budget is None:
                        raise RuntimeBudgetError(
                            "runtime budget profile disappeared before isolated execution",
                            status="runtime_budget_profile_missing",
                        )
                    if actual_implementation.loader_id not in self.artifact_loaders.loaders:
                        raise RuntimeBudgetError(
                            "isolated worker loader is unavailable",
                            status="artifact_loader_unavailable",
                        )
                    result = self.isolated_worker_executor.execute(
                        actual_implementation.loader_id, artifact_snapshots, step, context, feedback, budget,
                        confine_io=confined_required,
                        native_sandbox=native_sandbox_required,
                    )
                    output = result.output
                    self.last_isolated_worker_results[capability] = {
                        "wall_millis": result.wall_millis,
                        "cpu_millis": result.cpu_millis,
                        "peak_rss_delta_bytes": result.peak_rss_delta_bytes,
                        "exit_code": result.exit_code,
                        "artifact_rehash_bytes": result.artifact_rehash_bytes,
                        "platform_sandbox_backend": result.platform_sandbox_backend,
                        "native_inference_calls": result.native_inference_calls,
                        "native_output": list(result.native_output),
                        "runtime_family": result.runtime_family,
                    }
                elif runtime_budget_required:
                    budget = self.runtime_budget_profiles.get(capability)
                    if budget is None:
                        raise RuntimeBudgetError(
                            "runtime budget profile disappeared before execution",
                            status="runtime_budget_profile_missing",
                        )
                    output, measurement = self.runtime_observer.measure(
                        lambda: self.artifact_loaders.execute(
                            actual_implementation.loader_id, artifact_snapshots, step, context, feedback
                        )
                    )
                    self.last_runtime_measurements[capability] = measurement
                    violations = measurement.violations(budget)
                    if violations:
                        raise CapabilityArtifactError(
                            f"capability {capability!r} exceeded measured runtime budget: {', '.join(violations)}",
                            status="runtime_budget_exceeded",
                            output=output,
                        )
                else:
                    output = self.artifact_loaders.execute(
                        actual_implementation.loader_id, artifact_snapshots, step, context, feedback
                    )
            except (RuntimeBudgetError, IsolatedWorkerError) as exc:
                raise CapabilityArtifactError(str(exc), status=exc.status) from exc
            except ArtifactLoaderError as exc:
                raise CapabilityArtifactError(
                    str(exc), status="artifact_loader_error"
                ) from exc
        else:
            output = self.handlers[capability](step, context, feedback)
        if expected is not None:
            self._validate_schema(expected.output_schema, output, "output", output=output)
        return output

    def _validate_schema(
        self, schema_id: str, value: Any, phase: str, *, output: Any = None
    ) -> None:
        try:
            self.schemas.validate(schema_id, value)
        except SchemaUnavailableError as exc:
            raise CapabilitySchemaError(
                str(exc), status="schema_unavailable", phase=phase,
                schema_id=schema_id, output=output,
            ) from exc
        except SchemaValidationError as exc:
            status = f"{phase}_schema_failed"
            raise CapabilitySchemaError(
                f"{schema_id}: {exc}", status=status, phase=phase,
                schema_id=schema_id, output=output,
            ) from exc


    def verify_output(
        self,
        capability: str,
        step: StepSpec,
        value: Any,
        evidence: dict[str, Any],
    ) -> tuple[Any, Any]:
        actual = self.contracts.get(capability)
        if actual is None:
            # Legacy programs without contracts retain the old verifier path.
            from .verification import normalize_for_rules, verify
            normalized = normalize_for_rules(value, step.acceptance)
            return normalized, verify(normalized, step.acceptance, evidence)
        try:
            return self.verifiers.evaluate(
                actual.verifier_profile, value, step.acceptance, evidence
            )
        except VerifierUnavailableError as exc:
            raise CapabilityVerifierError(
                str(exc), status="verifier_unavailable", output=value
            ) from exc
        except VerifierPolicyError as exc:
            raise CapabilityVerifierError(
                str(exc), status="verifier_policy_failed", output=value
            ) from exc
        except VerifierExecutionError as exc:
            raise CapabilityVerifierError(
                str(exc), status="verifier_error", output=value
            ) from exc

    def verifier_status(
        self,
        capability: str,
        expected: CapabilityContract | None,
        expected_manifest: CapabilityManifest | None,
        rules: tuple[Any, ...],
    ) -> tuple[str, str | None]:
        if not self.is_installed(capability):
            return "unavailable", None
        actual = self.contracts.get(capability)
        if expected is None:
            return "legacy_unchecked", None
        if actual is None:
            return "descriptor_missing", None
        try:
            digest = self.verifiers.digest(actual.verifier_profile)
        except VerifierUnavailableError:
            return "verifier_unavailable", None
        if actual.verifier_profile != expected.verifier_profile:
            return "mismatch", digest
        if (expected_manifest is not None
                and digest != expected_manifest.verifier_profile_sha256):
            return "binding_mismatch", digest
        try:
            self.verifiers.validate_rules(actual.verifier_profile, rules)
        except VerifierPolicyError:
            return "policy_failed", digest
        return "verified", digest


    def resolve_capability(self, capability_id: str, expected_manifest: CapabilityManifest):
        """Resolve an abstract capability to currently authorized implementations.

        Experiment 038 deliberately keeps discovery separate from execution: the
        resolver may rank only implementations whose exact capability manifest,
        publisher authority, freshness policy, loader, and artifact availability
        can be preflighted under the existing boundaries.
        """
        from .capability_resolution import resolve_capability

        return resolve_capability(self, capability_id, expected_manifest)


    def implementation_status(
        self, capability: str, expected: ImplementationManifest | None
    ) -> tuple[str, str | None, tuple[str, ...]]:
        if not self.is_installed(capability):
            return "unavailable", None, ()
        actual = self.implementation_manifests.get(capability)
        if expected is None:
            if capability in self.artifact_implementations:
                return "unbound", actual.digest if actual is not None else None, ()
            return "legacy_unbound", None, ()
        if actual is None:
            return "implementation_manifest_missing", None, ()
        artifact_digests = tuple(item.sha256 for item in actual.artifacts)
        if actual.digest != expected.digest:
            return "implementation_manifest_mismatch", actual.digest, artifact_digests
        capability_manifest = self.manifests.get(capability)
        if capability_manifest is None or (
            actual.capability_manifest_sha256 != capability_manifest.digest
        ):
            return "implementation_capability_mismatch", actual.digest, artifact_digests
        if actual.loader_id not in self.artifact_loaders.loaders:
            return "artifact_loader_unavailable", actual.digest, artifact_digests
        try:
            for descriptor in actual.artifacts:
                self.artifacts.snapshot(descriptor)
        except ArtifactUnavailableError:
            if all(self.artifact_acquirer.has_source(item) for item in actual.artifacts):
                return "artifact_acquirable", actual.digest, artifact_digests
            return "artifact_unavailable", actual.digest, artifact_digests
        except ArtifactIntegrityError:
            if all(self.artifact_acquirer.has_source(item) for item in actual.artifacts):
                return "artifact_repairable", actual.digest, artifact_digests
            return "artifact_integrity_failed", actual.digest, artifact_digests
        return "verified", actual.digest, artifact_digests


    def manifest_status(
        self, capability: str, expected: CapabilityManifest | None
    ) -> tuple[str, str | None]:
        if not self.is_installed(capability):
            return "unavailable", None
        actual = self.manifests.get(capability)
        if expected is None:
            return "unbound", actual.digest if actual is not None else None
        if actual is None:
            return "manifest_missing", None
        if actual.digest != expected.digest:
            return "mismatch", actual.digest
        try:
            actual.assert_schema_binding(self.schemas)
        except (ManifestError, SchemaUnavailableError):
            return "schema_binding_mismatch", actual.digest
        try:
            actual.assert_verifier_binding(self.verifiers)
        except ManifestError:
            return "verifier_binding_mismatch", actual.digest
        return "verified", actual.digest

    def contract_status(
        self, capability: str, expected: CapabilityContract | None
    ) -> tuple[str, str | None]:
        if not self.is_installed(capability):
            return "unavailable", None
        actual = self.contracts.get(capability)
        if expected is None:
            return "legacy_unchecked", actual.fingerprint if actual is not None else None
        if actual is None:
            return "descriptor_missing", None
        if actual.fingerprint != expected.fingerprint:
            return "mismatch", actual.fingerprint
        return "verified", actual.fingerprint


def build_default_registry(model_backend: ModelBackend) -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register("model.text", model_backend.generate, TEXT_MODEL_CONTRACT)
    registry.register("tool.math", _math_handler, MATH_CONTRACT)
    registry.register("tool.template", _template_handler, TEMPLATE_CONTRACT)
    registry.register("tool.records", _records_handler, RECORDS_CONTRACT)
    registry.register("tool.literal", _literal_handler, LITERAL_CONTRACT)
    registry.register("tool.relations", _relations_handler, RELATIONS_CONTRACT)
    registry.register(
        "tool.comparison_text", _comparison_text_handler, COMPARISON_TEXT_CONTRACT
    )
    return registry


def _relations_handler(step: StepSpec, context: dict[str, Any], feedback: list[str]) -> Any:
    source_name = step.input.get("source")
    source = context.get(source_name) if isinstance(source_name, str) else None
    if not isinstance(source, dict) or not isinstance(source.get("output"), str):
        return {"status": "unsupported", "checks": [], "reason": "缺少指定依赖的文本证据"}
    return assess_relations(source["output"], step.input.get("claims"))


def _comparison_text_handler(step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
    del feedback
    source_name = step.input.get("source")
    source = context.get(source_name)
    if not isinstance(source, dict) or not isinstance(source.get("output"), str):
        raise CapabilityError("tool.comparison_text 缺少指定文本证据")
    try:
        return render_comparison(
            source["output"], step.input.get("claims"), step.input.get("include_all_metrics", True)
        )
    except (FactError, ValueError) as exc:
        raise CapabilityError(str(exc)) from exc


def _literal_handler(
    step: StepSpec, context: dict[str, Any], feedback: list[str]
) -> Any:
    del context, feedback
    if "value" not in step.input:
        raise CapabilityError("tool.literal requires input.value")
    value = step.input["value"]
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


_OPERATORS: dict[type[ast.AST], Callable[..., Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_math(expression: str) -> Decimal:
    node = ast.parse(expression, mode="eval")

    def evaluate(item: ast.AST) -> Decimal:
        if isinstance(item, ast.Expression):
            return evaluate(item.body)
        if isinstance(item, ast.Constant) and type(item.value) in (int, float):
            return Decimal(str(item.value))
        if isinstance(item, ast.BinOp) and type(item.op) in _OPERATORS:
            left = evaluate(item.left)
            right = evaluate(item.right)
            if isinstance(item.op, ast.Pow) and abs(right) > 12:
                raise CapabilityError("exponent is outside the safe demo range")
            return _OPERATORS[type(item.op)](left, right)
        if isinstance(item, ast.UnaryOp) and type(item.op) in _OPERATORS:
            return _OPERATORS[type(item.op)](evaluate(item.operand))
        raise CapabilityError("expression contains unsupported syntax")

    return evaluate(node)


def _math_handler(step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
    del context, feedback
    expression = step.input.get("expression")
    if not isinstance(expression, str):
        raise CapabilityError("tool.math requires an expression string")
    value = _safe_math(expression)
    rendered = format(value.normalize(), "f")
    return "0" if rendered in ("-0", "") else rendered


def _template_handler(step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
    del feedback
    template = step.input.get("template")
    if not isinstance(template, str):
        raise CapabilityError("tool.template requires a template string")
    template_context = {
        name: evidence.get("output", evidence)
        if isinstance(evidence, dict)
        else evidence
        for name, evidence in context.items()
    }
    try:
        return template.format(**template_context)
    except KeyError as exc:
        raise CapabilityError(f"template references unavailable step: {exc.args[0]}") from exc


def _records_handler(step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
    del context, feedback
    records = step.input.get("records")
    where = step.input.get("where", {})
    operation = step.input.get("operation")
    if not isinstance(records, list) or not all(isinstance(item, dict) for item in records):
        raise CapabilityError("tool.records requires a list of record objects")
    if not isinstance(where, dict):
        raise CapabilityError("tool.records where must be an object")
    if not isinstance(operation, dict) or not isinstance(operation.get("op"), str):
        raise CapabilityError("tool.records requires an operation object")

    selected = [
        record
        for record in records
        if all(record.get(field_name) == expected for field_name, expected in where.items())
    ]
    op = operation["op"]
    if op == "count":
        return str(len(selected))

    field_name = operation.get("field")
    if not isinstance(field_name, str) or not field_name:
        raise CapabilityError(f"tool.records operation {op!r} requires a field")
    if not selected:
        raise CapabilityError("tool.records selection is empty")
    try:
        values = [Decimal(str(record[field_name])) for record in selected]
    except (KeyError, ValueError) as exc:
        raise CapabilityError(
            f"tool.records field {field_name!r} must exist and contain numbers"
        ) from exc

    if op == "sum":
        result = sum(values, Decimal(0))
    elif op == "average":
        result = sum(values, Decimal(0)) / Decimal(len(values))
    elif op == "min":
        result = min(values)
    elif op == "max":
        result = max(values)
    else:
        raise CapabilityError(f"unsupported tool.records operation {op!r}")

    rendered = format(result.normalize(), "f")
    return "0" if rendered in ("-0", "") else rendered
