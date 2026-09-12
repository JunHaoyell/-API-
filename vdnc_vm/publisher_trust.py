from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from typing import Any

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
    _CRYPTOGRAPHY_AVAILABLE = True
except ImportError:  # pragma: no cover - optional until publisher enforcement is used
    InvalidSignature = Exception  # type: ignore[assignment,misc]
    serialization = None  # type: ignore[assignment]
    Ed25519PrivateKey = None  # type: ignore[assignment,misc]
    Ed25519PublicKey = None  # type: ignore[assignment,misc]
    _CRYPTOGRAPHY_AVAILABLE = False


def _require_cryptography() -> None:
    if not _CRYPTOGRAPHY_AVAILABLE:
        raise PublisherTrustError(
            "Ed25519 publisher verification requires the 'cryptography' package",
            status="publisher_crypto_unavailable",
        )


class PublisherTrustError(ValueError):
    """Raised when publisher metadata or a signature chain is not trustworthy."""

    def __init__(self, message: str, *, status: str = "publisher_verification_failed") -> None:
        super().__init__(message)
        self.status = status


_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _b64decode(value: str) -> bytes:
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        raise PublisherTrustError(
            "signature_b64 must be canonical base64",
            status="publisher_signature_malformed",
        ) from exc
    if base64.b64encode(raw).decode("ascii") != value:
        raise PublisherTrustError(
            "signature_b64 must use canonical base64 encoding",
            status="publisher_signature_malformed",
        )
    return raw


@dataclass(frozen=True)
class SignedDigestEnvelope:
    """Detached Ed25519 signature over a typed content digest.

    The signed payload is domain separated and includes object type, publisher id,
    key id and exact sha256 identity.  Signatures therefore cannot be moved between
    capability and implementation objects or between publisher namespaces.
    """

    publisher_id: str
    key_id: str
    object_type: str
    object_sha256: str
    signature_b64: str
    algorithm: str = "ed25519"
    envelope_version: str = "1"

    @classmethod
    def from_dict(cls, data: Any) -> "SignedDigestEnvelope":
        if not isinstance(data, dict):
            raise PublisherTrustError(
                "signed envelope must be an object", status="publisher_signature_malformed"
            )
        allowed = {
            "envelope_version",
            "algorithm",
            "publisher_id",
            "key_id",
            "object_type",
            "object_sha256",
            "signature_b64",
        }
        if set(data) != allowed:
            extra = sorted(set(data) - allowed)
            missing = sorted(allowed - set(data))
            raise PublisherTrustError(
                f"signed envelope field mismatch; missing={missing}, extra={extra}",
                status="publisher_signature_malformed",
            )
        if data.get("envelope_version") != "1" or data.get("algorithm") != "ed25519":
            raise PublisherTrustError(
                "unsupported publisher signature envelope",
                status="publisher_signature_malformed",
            )
        for field_name in ("publisher_id", "key_id", "object_type"):
            value = data.get(field_name)
            if not isinstance(value, str) or _ID_RE.fullmatch(value) is None:
                raise PublisherTrustError(
                    f"{field_name} is invalid", status="publisher_signature_malformed"
                )
        digest = data.get("object_sha256")
        if not isinstance(digest, str) or _DIGEST_RE.fullmatch(digest) is None:
            raise PublisherTrustError(
                "object_sha256 must be lowercase sha256:<64 hex>",
                status="publisher_signature_malformed",
            )
        signature = data.get("signature_b64")
        if not isinstance(signature, str):
            raise PublisherTrustError(
                "signature_b64 must be a string", status="publisher_signature_malformed"
            )
        raw = _b64decode(signature)
        if len(raw) != 64:
            raise PublisherTrustError(
                "Ed25519 signature must contain 64 bytes",
                status="publisher_signature_malformed",
            )
        return cls(
            publisher_id=data["publisher_id"],
            key_id=data["key_id"],
            object_type=data["object_type"],
            object_sha256=digest,
            signature_b64=signature,
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "envelope_version": self.envelope_version,
            "algorithm": self.algorithm,
            "publisher_id": self.publisher_id,
            "key_id": self.key_id,
            "object_type": self.object_type,
            "object_sha256": self.object_sha256,
            "signature_b64": self.signature_b64,
        }

    def signing_payload(self) -> bytes:
        return _canonical(
            {
                "domain": "vdnc.publisher-signature/v1",
                "envelope_version": self.envelope_version,
                "algorithm": self.algorithm,
                "publisher_id": self.publisher_id,
                "key_id": self.key_id,
                "object_type": self.object_type,
                "object_sha256": self.object_sha256,
            }
        )


@dataclass(frozen=True)
class SignedManifestChain:
    capability: SignedDigestEnvelope
    implementation: SignedDigestEnvelope
    chain_version: str = "1"

    def as_dict(self) -> dict[str, object]:
        return {
            "chain_version": self.chain_version,
            "capability": self.capability.as_dict(),
            "implementation": self.implementation.as_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SignedManifestChain":
        if not isinstance(data, dict) or set(data) != {
            "chain_version", "capability", "implementation"
        }:
            raise PublisherTrustError(
                "signed manifest chain is malformed", status="publisher_chain_malformed"
            )
        if data.get("chain_version") != "1":
            raise PublisherTrustError(
                "unsupported signed manifest chain version",
                status="publisher_chain_malformed",
            )
        return cls(
            capability=SignedDigestEnvelope.from_dict(data.get("capability")),
            implementation=SignedDigestEnvelope.from_dict(data.get("implementation")),
        )


@dataclass(frozen=True)
class SignedReleaseEnvelope:
    """Signed release/freshness authorization for one concrete implementation.

    The release scope is stable across versions, while release_epoch must increase
    monotonically within that scope. The exact capability and implementation
    manifest digests are signed so an old release number cannot be moved onto new
    content (or vice versa).
    """

    publisher_id: str
    key_id: str
    release_scope: str
    implementation_id: str
    release_epoch: int
    capability_manifest_sha256: str
    implementation_manifest_sha256: str
    signature_b64: str
    algorithm: str = "ed25519"
    envelope_version: str = "1"

    def __post_init__(self) -> None:
        for field_name in ("publisher_id", "key_id", "release_scope", "implementation_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or _ID_RE.fullmatch(value) is None:
                raise PublisherTrustError(
                    f"{field_name} is invalid", status="publisher_release_malformed"
                )
        if not isinstance(self.release_epoch, int) or isinstance(self.release_epoch, bool) or self.release_epoch < 0:
            raise PublisherTrustError(
                "release_epoch must be a non-negative integer",
                status="publisher_release_malformed",
            )
        for digest in (self.capability_manifest_sha256, self.implementation_manifest_sha256):
            if not isinstance(digest, str) or _DIGEST_RE.fullmatch(digest) is None:
                raise PublisherTrustError(
                    "release manifest digest is invalid", status="publisher_release_malformed"
                )
        if self.envelope_version != "1" or self.algorithm != "ed25519":
            raise PublisherTrustError(
                "unsupported publisher release envelope",
                status="publisher_release_malformed",
            )
        raw = _b64decode(self.signature_b64)
        if len(raw) != 64:
            raise PublisherTrustError(
                "Ed25519 release signature must contain 64 bytes",
                status="publisher_release_malformed",
            )

    @classmethod
    def from_dict(cls, data: Any) -> "SignedReleaseEnvelope":
        if not isinstance(data, dict):
            raise PublisherTrustError(
                "signed release envelope must be an object",
                status="publisher_release_malformed",
            )
        allowed = {
            "envelope_version", "algorithm", "publisher_id", "key_id",
            "release_scope", "implementation_id", "release_epoch",
            "capability_manifest_sha256", "implementation_manifest_sha256",
            "signature_b64",
        }
        if set(data) != allowed:
            raise PublisherTrustError(
                "signed release envelope field mismatch",
                status="publisher_release_malformed",
            )
        return cls(**data)

    def as_dict(self) -> dict[str, object]:
        return {
            "envelope_version": self.envelope_version,
            "algorithm": self.algorithm,
            "publisher_id": self.publisher_id,
            "key_id": self.key_id,
            "release_scope": self.release_scope,
            "implementation_id": self.implementation_id,
            "release_epoch": self.release_epoch,
            "capability_manifest_sha256": self.capability_manifest_sha256,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
            "signature_b64": self.signature_b64,
        }

    def signing_payload(self) -> bytes:
        return _canonical({
            "domain": "vdnc.publisher-release/v1",
            "envelope_version": self.envelope_version,
            "algorithm": self.algorithm,
            "publisher_id": self.publisher_id,
            "key_id": self.key_id,
            "release_scope": self.release_scope,
            "implementation_id": self.implementation_id,
            "release_epoch": self.release_epoch,
            "capability_manifest_sha256": self.capability_manifest_sha256,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
        })


@dataclass(frozen=True)
class PublisherSigner:
    """Test/release helper holding an Ed25519 private key.

    Runtime verification only needs PublisherTrustStore; private keys are never
    stored in the VM trust store.
    """

    publisher_id: str
    key_id: str
    private_key: Ed25519PrivateKey

    @classmethod
    def from_seed(cls, publisher_id: str, key_id: str, seed: bytes) -> "PublisherSigner":
        _require_cryptography()
        if len(seed) != 32:
            raise ValueError("Ed25519 private seed must be exactly 32 bytes")
        return cls(publisher_id, key_id, Ed25519PrivateKey.from_private_bytes(seed))

    @property
    def public_key_bytes(self) -> bytes:
        _require_cryptography()
        return self.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    def sign(self, object_type: str, object_sha256: str) -> SignedDigestEnvelope:
        _require_cryptography()
        if _ID_RE.fullmatch(object_type) is None:
            raise ValueError("object_type is invalid")
        if _DIGEST_RE.fullmatch(object_sha256) is None:
            raise ValueError("object_sha256 is invalid")
        unsigned = SignedDigestEnvelope(
            publisher_id=self.publisher_id,
            key_id=self.key_id,
            object_type=object_type,
            object_sha256=object_sha256,
            signature_b64=base64.b64encode(b"\x00" * 64).decode("ascii"),
        )
        signature = self.private_key.sign(unsigned.signing_payload())
        return SignedDigestEnvelope(
            publisher_id=self.publisher_id,
            key_id=self.key_id,
            object_type=object_type,
            object_sha256=object_sha256,
            signature_b64=base64.b64encode(signature).decode("ascii"),
        )


    def sign_release(
        self,
        *,
        release_scope: str,
        implementation_id: str,
        release_epoch: int,
        capability_manifest_sha256: str,
        implementation_manifest_sha256: str,
    ) -> SignedReleaseEnvelope:
        _require_cryptography()
        unsigned = SignedReleaseEnvelope(
            publisher_id=self.publisher_id,
            key_id=self.key_id,
            release_scope=release_scope,
            implementation_id=implementation_id,
            release_epoch=release_epoch,
            capability_manifest_sha256=capability_manifest_sha256,
            implementation_manifest_sha256=implementation_manifest_sha256,
            signature_b64=base64.b64encode(b"\x00" * 64).decode("ascii"),
        )
        signature = self.private_key.sign(unsigned.signing_payload())
        return SignedReleaseEnvelope(
            publisher_id=self.publisher_id,
            key_id=self.key_id,
            release_scope=release_scope,
            implementation_id=implementation_id,
            release_epoch=release_epoch,
            capability_manifest_sha256=capability_manifest_sha256,
            implementation_manifest_sha256=implementation_manifest_sha256,
            signature_b64=base64.b64encode(signature).decode("ascii"),
        )


@dataclass
class PublisherTrustStore:
    """Explicit trusted-key registry for publisher signature verification."""

    trusted_keys: dict[tuple[str, str], bytes] = field(default_factory=dict)
    revoked_keys: set[tuple[str, str]] = field(default_factory=set)
    verification_calls: int = 0
    verified_chains: int = 0

    def trust_key(self, publisher_id: str, key_id: str, public_key: bytes) -> None:
        _require_cryptography()
        if _ID_RE.fullmatch(publisher_id) is None or _ID_RE.fullmatch(key_id) is None:
            raise PublisherTrustError("publisher_id/key_id is invalid", status="publisher_key_invalid")
        if not isinstance(public_key, bytes) or len(public_key) != 32:
            raise PublisherTrustError(
                "Ed25519 public key must contain 32 bytes", status="publisher_key_invalid"
            )
        # Parse now so invalid encodings fail at trust-install time.
        try:
            Ed25519PublicKey.from_public_bytes(public_key)
        except ValueError as exc:
            raise PublisherTrustError("invalid Ed25519 public key", status="publisher_key_invalid") from exc
        key = (publisher_id, key_id)
        self.trusted_keys[key] = bytes(public_key)
        self.revoked_keys.discard(key)

    def revoke_key(self, publisher_id: str, key_id: str) -> None:
        self.revoked_keys.add((publisher_id, key_id))

    def verify(
        self,
        envelope: SignedDigestEnvelope,
        *,
        expected_type: str,
        expected_sha256: str,
    ) -> None:
        _require_cryptography()
        self.verification_calls += 1
        if envelope.object_type != expected_type:
            raise PublisherTrustError(
                f"publisher signature object type mismatch: expected {expected_type!r}, got {envelope.object_type!r}",
                status="publisher_signature_type_mismatch",
            )
        if envelope.object_sha256 != expected_sha256:
            raise PublisherTrustError(
                f"publisher signature digest mismatch: expected {expected_sha256}, got {envelope.object_sha256}",
                status="publisher_signature_digest_mismatch",
            )
        key_ref = (envelope.publisher_id, envelope.key_id)
        if key_ref in self.revoked_keys:
            raise PublisherTrustError(
                f"publisher key {envelope.publisher_id}/{envelope.key_id} is revoked",
                status="publisher_key_revoked",
            )
        public_bytes = self.trusted_keys.get(key_ref)
        if public_bytes is None:
            raise PublisherTrustError(
                f"publisher key {envelope.publisher_id}/{envelope.key_id} is not trusted",
                status="publisher_key_untrusted",
            )
        signature = _b64decode(envelope.signature_b64)
        try:
            Ed25519PublicKey.from_public_bytes(public_bytes).verify(
                signature, envelope.signing_payload()
            )
        except InvalidSignature as exc:
            raise PublisherTrustError(
                "publisher signature verification failed",
                status="publisher_signature_invalid",
            ) from exc

    def verify_release(
        self,
        envelope: SignedReleaseEnvelope,
        *,
        expected_publisher_id: str,
        expected_release_scope: str,
        expected_implementation_id: str,
        capability_manifest_sha256: str,
        implementation_manifest_sha256: str,
    ) -> None:
        _require_cryptography()
        self.verification_calls += 1
        if envelope.publisher_id != expected_publisher_id:
            raise PublisherTrustError(
                "release publisher mismatch", status="publisher_release_publisher_mismatch"
            )
        if envelope.release_scope != expected_release_scope:
            raise PublisherTrustError(
                "release scope mismatch", status="publisher_release_scope_mismatch"
            )
        if envelope.implementation_id != expected_implementation_id:
            raise PublisherTrustError(
                "release implementation mismatch",
                status="publisher_release_implementation_mismatch",
            )
        if envelope.capability_manifest_sha256 != capability_manifest_sha256 or envelope.implementation_manifest_sha256 != implementation_manifest_sha256:
            raise PublisherTrustError(
                "release digest binding mismatch",
                status="publisher_release_digest_mismatch",
            )
        key_ref = (envelope.publisher_id, envelope.key_id)
        if key_ref in self.revoked_keys:
            raise PublisherTrustError(
                f"publisher key {envelope.publisher_id}/{envelope.key_id} is revoked",
                status="publisher_key_revoked",
            )
        public_bytes = self.trusted_keys.get(key_ref)
        if public_bytes is None:
            raise PublisherTrustError(
                f"publisher key {envelope.publisher_id}/{envelope.key_id} is not trusted",
                status="publisher_key_untrusted",
            )
        try:
            Ed25519PublicKey.from_public_bytes(public_bytes).verify(
                _b64decode(envelope.signature_b64), envelope.signing_payload()
            )
        except InvalidSignature as exc:
            raise PublisherTrustError(
                "publisher release signature verification failed",
                status="publisher_release_signature_invalid",
            ) from exc

    def verify_chain(
        self,
        chain: SignedManifestChain,
        *,
        capability_manifest_sha256: str,
        implementation_manifest_sha256: str,
    ) -> None:
        self.verify(
            chain.capability,
            expected_type="capability_manifest",
            expected_sha256=capability_manifest_sha256,
        )
        self.verify(
            chain.implementation,
            expected_type="implementation_manifest",
            expected_sha256=implementation_manifest_sha256,
        )
        # Experiment 033 policy: one publisher namespace owns the complete
        # capability→implementation authorization chain. Delegated third-party
        # implementations are intentionally deferred to a later experiment.
        if chain.capability.publisher_id != chain.implementation.publisher_id:
            raise PublisherTrustError(
                "capability and implementation signatures belong to different publishers",
                status="publisher_chain_mismatch",
            )
        self.verified_chains += 1
