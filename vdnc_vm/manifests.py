from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from .contracts import BUILTIN_CONTRACTS, CapabilityContract, ContractError
from .schema_validation import ExecutableSchemaRegistry, SchemaUnavailableError, build_default_schema_registry
from .verifier_profiles import (
    VerifierProfileRegistry,
    VerifierProfileError,
    build_default_verifier_registry,
)


class ManifestError(ValueError):
    """Raised when a capability manifest is malformed or internally inconsistent."""


_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True)
class CapabilityManifest:
    """Content-bound descriptor for an abstract neural/tool capability.

    ``capability_id`` names the abstract interface being requested. It is
    deliberately separate from the registry key used to select a concrete
    implementation, so multiple implementations may satisfy one manifest.
    """

    capability_id: str
    contract: CapabilityContract
    input_schema_sha256: str
    output_schema_sha256: str
    verifier_profile_sha256: str
    manifest_version: str = "2"

    @classmethod
    def from_contract(
        cls,
        capability_id: str,
        contract: CapabilityContract,
        schemas: ExecutableSchemaRegistry,
        verifiers: VerifierProfileRegistry | None = None,
    ) -> "CapabilityManifest":
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise ManifestError("capability_id must be a non-empty string")
        verifiers = verifiers or build_default_verifier_registry()
        try:
            input_digest = schemas.digest(contract.input_schema)
            output_digest = schemas.digest(contract.output_schema)
            verifier_digest = verifiers.digest(contract.verifier_profile)
        except (SchemaUnavailableError, VerifierProfileError) as exc:
            raise ManifestError(str(exc)) from exc
        return cls(
            capability_id=capability_id,
            contract=contract,
            input_schema_sha256=input_digest,
            output_schema_sha256=output_digest,
            verifier_profile_sha256=verifier_digest,
            manifest_version="2",
        )

    @classmethod
    def from_dict(cls, data: Any) -> "CapabilityManifest":
        if not isinstance(data, dict):
            raise ManifestError("capability_manifest must be an object")
        allowed = {
            "manifest_version",
            "capability_id",
            "contract",
            "input_schema_sha256",
            "output_schema_sha256",
            "verifier_profile_sha256",
        }
        extra = set(data) - allowed
        if extra:
            raise ManifestError(
                f"capability_manifest has unknown fields: {sorted(extra)}"
            )
        missing = allowed - set(data)
        if missing:
            raise ManifestError(
                f"capability_manifest is missing fields: {sorted(missing)}"
            )
        if data.get("manifest_version") != "2":
            raise ManifestError("capability_manifest.manifest_version must equal '2'")
        capability_id = data.get("capability_id")
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise ManifestError(
                "capability_manifest.capability_id must be a non-empty string"
            )
        try:
            contract = CapabilityContract.from_dict(data.get("contract"))
        except ContractError as exc:
            raise ManifestError(str(exc)) from exc
        input_digest = data.get("input_schema_sha256")
        output_digest = data.get("output_schema_sha256")
        verifier_digest = data.get("verifier_profile_sha256")
        for field, value in (
            ("input_schema_sha256", input_digest),
            ("output_schema_sha256", output_digest),
            ("verifier_profile_sha256", verifier_digest),
        ):
            if not isinstance(value, str) or _DIGEST_RE.fullmatch(value) is None:
                raise ManifestError(
                    f"capability_manifest.{field} must be lowercase sha256:<64 hex>"
                )
        return cls(
            capability_id=capability_id,
            contract=contract,
            input_schema_sha256=input_digest,
            output_schema_sha256=output_digest,
            verifier_profile_sha256=verifier_digest,
            manifest_version="2",
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "capability_id": self.capability_id,
            "contract": self.contract.as_dict(),
            "input_schema_sha256": self.input_schema_sha256,
            "output_schema_sha256": self.output_schema_sha256,
            "verifier_profile_sha256": self.verifier_profile_sha256,
        }

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(canonical).hexdigest()

    def assert_schema_binding(self, schemas: ExecutableSchemaRegistry) -> None:
        """Fail closed if installed schema contents no longer match the manifest."""
        actual_input = schemas.digest(self.contract.input_schema)
        actual_output = schemas.digest(self.contract.output_schema)
        if actual_input != self.input_schema_sha256:
            raise ManifestError(
                f"input schema digest mismatch for {self.contract.input_schema!r}: "
                f"expected {self.input_schema_sha256}, got {actual_input}"
            )
        if actual_output != self.output_schema_sha256:
            raise ManifestError(
                f"output schema digest mismatch for {self.contract.output_schema!r}: "
                f"expected {self.output_schema_sha256}, got {actual_output}"
            )


    def assert_verifier_binding(self, verifiers: VerifierProfileRegistry) -> None:
        """Fail closed if the installed verifier profile semantics drifted."""
        try:
            actual = verifiers.digest(self.contract.verifier_profile)
        except VerifierProfileError as exc:
            raise ManifestError(str(exc)) from exc
        if actual != self.verifier_profile_sha256:
            raise ManifestError(
                f"verifier profile digest mismatch for {self.contract.verifier_profile!r}: "
                f"expected {self.verifier_profile_sha256}, got {actual}"
            )


def _make_builtin_manifests() -> dict[str, CapabilityManifest]:
    schemas = build_default_schema_registry()
    verifiers = build_default_verifier_registry()
    return {
        name: CapabilityManifest.from_contract(name, contract, schemas, verifiers)
        for name, contract in BUILTIN_CONTRACTS.items()
    }


# Immutable descriptors containing only strings and a frozen CapabilityContract.
# They are safe to reuse across compilers and runtimes.
BUILTIN_MANIFESTS = _make_builtin_manifests()
