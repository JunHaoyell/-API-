from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from .artifacts import ArtifactDescriptor, ArtifactError


class ImplementationManifestError(ValueError):
    """Raised when a concrete implementation manifest is malformed."""


_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True)
class ImplementationManifest:
    """Bind a concrete implementation to an abstract capability and artifacts.

    The capability manifest stays model/implementation independent.  This
    second descriptor is intentionally concrete: it binds one implementation
    identity, its trusted loader id, and the byte identities of all artifacts
    that loader is allowed to consume.
    """

    implementation_id: str
    capability_manifest_sha256: str
    loader_id: str
    artifacts: tuple[ArtifactDescriptor, ...]
    implementation_manifest_version: str = "1"

    @classmethod
    def from_dict(cls, data: Any) -> "ImplementationManifest":
        if not isinstance(data, dict):
            raise ImplementationManifestError("implementation_manifest must be an object")
        allowed = {
            "implementation_manifest_version",
            "implementation_id",
            "capability_manifest_sha256",
            "loader_id",
            "artifacts",
        }
        extra = set(data) - allowed
        missing = allowed - set(data)
        if extra:
            raise ImplementationManifestError(
                f"implementation_manifest has unknown fields: {sorted(extra)}"
            )
        if missing:
            raise ImplementationManifestError(
                f"implementation_manifest is missing fields: {sorted(missing)}"
            )
        if data.get("implementation_manifest_version") != "1":
            raise ImplementationManifestError(
                "implementation_manifest.implementation_manifest_version must equal '1'"
            )
        for field_name in ("implementation_id", "loader_id"):
            value = data.get(field_name)
            if not isinstance(value, str) or not value.strip():
                raise ImplementationManifestError(
                    f"implementation_manifest.{field_name} must be a non-empty string"
                )
        capability_digest = data.get("capability_manifest_sha256")
        if not isinstance(capability_digest, str) or _DIGEST_RE.fullmatch(capability_digest) is None:
            raise ImplementationManifestError(
                "implementation_manifest.capability_manifest_sha256 must be lowercase sha256:<64 hex>"
            )
        raw_artifacts = data.get("artifacts")
        if not isinstance(raw_artifacts, list) or not raw_artifacts:
            raise ImplementationManifestError(
                "implementation_manifest.artifacts must be a non-empty list"
            )
        try:
            artifacts = tuple(ArtifactDescriptor.from_dict(item) for item in raw_artifacts)
        except ArtifactError as exc:
            raise ImplementationManifestError(str(exc)) from exc
        identifiers = [item.artifact_id for item in artifacts]
        if len(set(identifiers)) != len(identifiers):
            raise ImplementationManifestError(
                "implementation_manifest.artifacts contains duplicate artifact_id values"
            )
        return cls(
            implementation_id=data["implementation_id"],
            capability_manifest_sha256=capability_digest,
            loader_id=data["loader_id"],
            artifacts=tuple(sorted(artifacts, key=lambda item: item.artifact_id)),
            implementation_manifest_version="1",
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "implementation_manifest_version": self.implementation_manifest_version,
            "implementation_id": self.implementation_id,
            "capability_manifest_sha256": self.capability_manifest_sha256,
            "loader_id": self.loader_id,
            "artifacts": [
                artifact.as_dict()
                for artifact in sorted(self.artifacts, key=lambda item: item.artifact_id)
            ],
        }

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(canonical).hexdigest()

    def assert_capability_binding(self, capability_manifest_digest: str) -> None:
        if self.capability_manifest_sha256 != capability_manifest_digest:
            raise ImplementationManifestError(
                "implementation manifest is bound to a different capability manifest: "
                f"expected {self.capability_manifest_sha256}, got {capability_manifest_digest}"
            )
