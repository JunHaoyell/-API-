from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class CacheAttestationError(RuntimeError):
    def __init__(self, message: str, *, status: str = "cache_attestation_invalid") -> None:
        super().__init__(message)
        self.status = status


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _atomic_write(path: Path, payload: bytes, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(8)}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb", closefd=True) as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp, path)
        try:
            dfd = os.open(path.parent, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


@dataclass(frozen=True)
class CacheAttestation:
    version: int
    artifact_id: str
    artifact_sha256: str
    artifact_size_bytes: int
    device: int
    inode: int
    size_bytes: int
    mtime_ns: int
    ctime_ns: int
    mac_sha256: str

    def unsigned_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "artifact_id": self.artifact_id,
            "artifact_sha256": self.artifact_sha256,
            "artifact_size_bytes": self.artifact_size_bytes,
            "device": self.device,
            "inode": self.inode,
            "size_bytes": self.size_bytes,
            "mtime_ns": self.mtime_ns,
            "ctime_ns": self.ctime_ns,
        }

    @property
    def digest(self) -> str:
        return "sha256:" + hashlib.sha256(canonical_json_bytes(self.unsigned_dict())).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        value = self.unsigned_dict()
        value["mac_sha256"] = self.mac_sha256
        return value

    @classmethod
    def from_dict(cls, value: object) -> "CacheAttestation":
        if not isinstance(value, dict):
            raise CacheAttestationError("cache attestation must be an object")
        required = {
            "version", "artifact_id", "artifact_sha256", "artifact_size_bytes",
            "device", "inode", "size_bytes", "mtime_ns", "ctime_ns", "mac_sha256",
        }
        if set(value) != required:
            raise CacheAttestationError("cache attestation fields are invalid")
        int_fields = ("version", "artifact_size_bytes", "device", "inode", "size_bytes", "mtime_ns", "ctime_ns")
        for name in int_fields:
            if type(value[name]) is not int:
                raise CacheAttestationError(f"cache attestation {name} must be an integer")
        for name in ("artifact_id", "artifact_sha256", "mac_sha256"):
            if not isinstance(value[name], str) or not value[name]:
                raise CacheAttestationError(f"cache attestation {name} must be a non-empty string")
        if value["version"] != 1:
            raise CacheAttestationError("unsupported cache attestation version")
        return cls(**value)


@dataclass
class CacheAttestationStore:
    root: Path
    full_hash_verifications: int = 0
    full_hash_bytes: int = 0
    attestation_hits: int = 0
    attestation_misses: int = 0
    invalid_attestations: int = 0

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.records_dir.mkdir(parents=True, exist_ok=True)
        if not self.key_path.exists():
            _atomic_write(self.key_path, secrets.token_bytes(32), mode=0o600)
        try:
            os.chmod(self.key_path, 0o600)
        except OSError:
            pass

    @property
    def records_dir(self) -> Path:
        return self.root / "records"

    @property
    def key_path(self) -> Path:
        return self.root / "host-attestation.key"

    def _key(self) -> bytes:
        key = self.key_path.read_bytes()
        if len(key) != 32:
            raise CacheAttestationError("cache attestation host key is invalid")
        return key

    @staticmethod
    def descriptor_key(artifact_id: str, sha256: str, size_bytes: int) -> str:
        material = canonical_json_bytes({
            "artifact_id": artifact_id,
            "sha256": sha256,
            "size_bytes": size_bytes,
        })
        return hashlib.sha256(material).hexdigest()

    def record_path(self, artifact_id: str, sha256: str, size_bytes: int) -> Path:
        return self.records_dir / f"{self.descriptor_key(artifact_id, sha256, size_bytes)}.json"

    def _mac(self, unsigned: dict[str, Any]) -> str:
        digest = hmac.new(self._key(), canonical_json_bytes(unsigned), hashlib.sha256).hexdigest()
        return "hmac-sha256:" + digest

    def create(self, descriptor, path: Path) -> CacheAttestation:
        stat = path.stat()
        unsigned = {
            "version": 1,
            "artifact_id": descriptor.artifact_id,
            "artifact_sha256": descriptor.sha256,
            "artifact_size_bytes": descriptor.size_bytes,
            "device": int(stat.st_dev),
            "inode": int(stat.st_ino),
            "size_bytes": int(stat.st_size),
            "mtime_ns": int(stat.st_mtime_ns),
            "ctime_ns": int(stat.st_ctime_ns),
        }
        attestation = CacheAttestation(**unsigned, mac_sha256=self._mac(unsigned))
        _atomic_write(
            self.record_path(descriptor.artifact_id, descriptor.sha256, descriptor.size_bytes),
            canonical_json_bytes(attestation.as_dict()),
            mode=0o600,
        )
        return attestation

    def load(self, descriptor, path: Path) -> CacheAttestation | None:
        record_path = self.record_path(descriptor.artifact_id, descriptor.sha256, descriptor.size_bytes)
        if not record_path.is_file():
            self.attestation_misses += 1
            return None
        try:
            attestation = CacheAttestation.from_dict(json.loads(record_path.read_text("utf-8")))
            if not hmac.compare_digest(attestation.mac_sha256, self._mac(attestation.unsigned_dict())):
                raise CacheAttestationError("cache attestation MAC mismatch")
            if (
                attestation.artifact_id != descriptor.artifact_id
                or attestation.artifact_sha256 != descriptor.sha256
                or attestation.artifact_size_bytes != descriptor.size_bytes
            ):
                raise CacheAttestationError("cache attestation descriptor binding mismatch")
            stat = path.stat()
            expected = (
                attestation.device, attestation.inode, attestation.size_bytes,
                attestation.mtime_ns, attestation.ctime_ns,
            )
            actual = (
                int(stat.st_dev), int(stat.st_ino), int(stat.st_size),
                int(stat.st_mtime_ns), int(stat.st_ctime_ns),
            )
            if expected != actual:
                self.attestation_misses += 1
                return None
        except CacheAttestationError:
            self.invalid_attestations += 1
            return None
        except Exception:
            self.invalid_attestations += 1
            return None
        self.attestation_hits += 1
        return attestation

    def note_full_hash(self, size_bytes: int) -> None:
        self.full_hash_verifications += 1
        self.full_hash_bytes += int(size_bytes)
