from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .publisher_trust import SignedReleaseEnvelope


class ReleaseFreshnessError(RuntimeError):
    def __init__(self, message: str, *, status: str = "publisher_release_rollback") -> None:
        super().__init__(message)
        self.status = status


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class ReleaseFloor:
    publisher_id: str
    release_scope: str
    implementation_id: str
    release_epoch: int
    implementation_manifest_sha256: str
    record_version: str = "1"

    @classmethod
    def from_envelope(cls, envelope: SignedReleaseEnvelope) -> "ReleaseFloor":
        return cls(
            publisher_id=envelope.publisher_id,
            release_scope=envelope.release_scope,
            implementation_id=envelope.implementation_id,
            release_epoch=envelope.release_epoch,
            implementation_manifest_sha256=envelope.implementation_manifest_sha256,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "record_version": self.record_version,
            "publisher_id": self.publisher_id,
            "release_scope": self.release_scope,
            "implementation_id": self.implementation_id,
            "release_epoch": self.release_epoch,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
        }

    @classmethod
    def from_dict(cls, raw: object) -> "ReleaseFloor":
        if not isinstance(raw, dict) or set(raw) != {
            "record_version", "publisher_id", "release_scope", "implementation_id",
            "release_epoch", "implementation_manifest_sha256",
        }:
            raise ReleaseFreshnessError("freshness record is malformed", status="publisher_freshness_state_invalid")
        if raw.get("record_version") != "1":
            raise ReleaseFreshnessError("unsupported freshness record", status="publisher_freshness_state_invalid")
        if not isinstance(raw.get("release_epoch"), int) or isinstance(raw.get("release_epoch"), bool) or raw["release_epoch"] < 0:
            raise ReleaseFreshnessError("invalid freshness epoch", status="publisher_freshness_state_invalid")
        for key in ("publisher_id", "release_scope", "implementation_id", "implementation_manifest_sha256"):
            if not isinstance(raw.get(key), str) or not raw[key]:
                raise ReleaseFreshnessError("invalid freshness record field", status="publisher_freshness_state_invalid")
        return cls(
            publisher_id=raw["publisher_id"],
            release_scope=raw["release_scope"],
            implementation_id=raw["implementation_id"],
            release_epoch=raw["release_epoch"],
            implementation_manifest_sha256=raw["implementation_manifest_sha256"],
        )


class BundleGenerationLookup(Protocol):
    def active_generation(self, bundle_id: str) -> str | None: ...


def _assert_not_rollback(current: ReleaseFloor | None, incoming: SignedReleaseEnvelope) -> None:
    if current is None:
        return
    if incoming.release_epoch < current.release_epoch:
        raise ReleaseFreshnessError(
            f"release rollback rejected for {incoming.release_scope!r}: "
            f"floor={current.release_epoch}, incoming={incoming.release_epoch}",
            status="publisher_release_rollback",
        )
    if incoming.release_epoch == current.release_epoch and incoming.implementation_manifest_sha256 != current.implementation_manifest_sha256:
        raise ReleaseFreshnessError(
            f"release epoch {incoming.release_epoch} is already bound to another implementation digest",
            status="publisher_release_equivocation",
        )


@dataclass
class ReleaseFreshnessStore:
    """In-memory monotonic release floor used by the default prototype VM."""

    floors: dict[tuple[str, str], ReleaseFloor] = field(default_factory=dict)
    pending: dict[tuple[str, str], ReleaseFloor] = field(default_factory=dict)
    checks: int = 0
    commits: int = 0
    recoveries: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @staticmethod
    def _key(publisher_id: str, release_scope: str) -> tuple[str, str]:
        return publisher_id, release_scope

    def recover(self, bundles: BundleGenerationLookup) -> None:
        with self._lock:
            for key, pending in list(self.pending.items()):
                if bundles.active_generation(pending.implementation_id) == pending.implementation_manifest_sha256:
                    current = self.floors.get(key)
                    if current is None or pending.release_epoch > current.release_epoch:
                        self.floors[key] = pending
                        self.commits += 1
                self.pending.pop(key, None)
            self.recoveries += 1

    def check(self, envelope: SignedReleaseEnvelope) -> None:
        with self._lock:
            self.checks += 1
            _assert_not_rollback(self.floors.get(self._key(envelope.publisher_id, envelope.release_scope)), envelope)

    def begin(self, envelope: SignedReleaseEnvelope) -> None:
        with self._lock:
            key = self._key(envelope.publisher_id, envelope.release_scope)
            _assert_not_rollback(self.floors.get(key), envelope)
            self.pending[key] = ReleaseFloor.from_envelope(envelope)

    def commit(self, envelope: SignedReleaseEnvelope) -> None:
        with self._lock:
            key = self._key(envelope.publisher_id, envelope.release_scope)
            current = self.floors.get(key)
            _assert_not_rollback(current, envelope)
            incoming = ReleaseFloor.from_envelope(envelope)
            if current != incoming:
                self.floors[key] = incoming
                self.commits += 1
            self.pending.pop(key, None)

    def floor(self, publisher_id: str, release_scope: str) -> ReleaseFloor | None:
        return self.floors.get(self._key(publisher_id, release_scope))


@dataclass
class PersistentReleaseFreshnessStore:
    """Crash-safe monotonic release floor with a pending publication journal.

    The pending record is durable before a bundle generation can be switched. On
    restart, recovery compares the pending implementation digest with the bundle's
    active generation: if the new generation became active, the floor is finalized;
    otherwise the pending record is discarded. This closes the crash window between
    bundle-pointer replacement and anti-rollback floor publication without making an
    uncompleted download permanently raise the floor.
    """

    root: str | os.PathLike[str]
    checks: int = 0
    commits: int = 0
    recoveries: int = 0
    _root: Path = field(init=False, repr=False)
    _guard: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self._root = Path(self.root) / "freshness"
        self.floors_dir.mkdir(parents=True, exist_ok=True)
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        self._recover_temps()

    @property
    def floors_dir(self) -> Path:
        return self._root / "floors"

    @property
    def pending_dir(self) -> Path:
        return self._root / "pending"

    @staticmethod
    def _key(publisher_id: str, release_scope: str) -> str:
        return hashlib.sha256(f"{publisher_id}\0{release_scope}".encode("utf-8")).hexdigest()

    def _floor_path(self, publisher_id: str, release_scope: str) -> Path:
        return self.floors_dir / f"{self._key(publisher_id, release_scope)}.json"

    def _pending_path(self, publisher_id: str, release_scope: str) -> Path:
        return self.pending_dir / f"{self._key(publisher_id, release_scope)}.json"

    def _recover_temps(self) -> None:
        for directory in (self.floors_dir, self.pending_dir):
            for path in directory.glob(".*.tmp.*"):
                path.unlink(missing_ok=True)

    def _atomic_write(self, path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
        with open(temp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp, path)
        _fsync_dir(path.parent)

    def _read(self, path: Path) -> ReleaseFloor | None:
        if not path.exists():
            return None
        try:
            return ReleaseFloor.from_dict(json.loads(path.read_text("utf-8")))
        except Exception as exc:
            # Fail closed: a malformed persisted floor cannot silently reset the
            # anti-rollback state to zero.
            if isinstance(exc, ReleaseFreshnessError):
                raise
            raise ReleaseFreshnessError(
                "persisted freshness state is unreadable", status="publisher_freshness_state_invalid"
            ) from exc

    def recover(self, bundles: BundleGenerationLookup) -> None:
        with self._guard:
            for path in list(self.pending_dir.glob("*.json")):
                try:
                    pending = self._read(path)
                except ReleaseFreshnessError:
                    # A torn/corrupt pending record grants no authority; remove it.
                    path.unlink(missing_ok=True)
                    continue
                if pending is None:
                    continue
                if bundles.active_generation(pending.implementation_id) == pending.implementation_manifest_sha256:
                    current = self._read(self._floor_path(pending.publisher_id, pending.release_scope))
                    if current is None or pending.release_epoch > current.release_epoch:
                        self._atomic_write(
                            self._floor_path(pending.publisher_id, pending.release_scope),
                            _canonical(pending.as_dict()),
                        )
                        self.commits += 1
                    elif pending.release_epoch == current.release_epoch and pending.implementation_manifest_sha256 != current.implementation_manifest_sha256:
                        raise ReleaseFreshnessError(
                            "recovery detected release equivocation", status="publisher_release_equivocation"
                        )
                path.unlink(missing_ok=True)
                _fsync_dir(self.pending_dir)
            self.recoveries += 1

    def check(self, envelope: SignedReleaseEnvelope) -> None:
        with self._guard:
            self.checks += 1
            current = self._read(self._floor_path(envelope.publisher_id, envelope.release_scope))
            _assert_not_rollback(current, envelope)

    def begin(self, envelope: SignedReleaseEnvelope) -> None:
        with self._guard:
            current = self._read(self._floor_path(envelope.publisher_id, envelope.release_scope))
            _assert_not_rollback(current, envelope)
            incoming = ReleaseFloor.from_envelope(envelope)
            self._atomic_write(
                self._pending_path(envelope.publisher_id, envelope.release_scope),
                _canonical(incoming.as_dict()),
            )

    def commit(self, envelope: SignedReleaseEnvelope) -> None:
        with self._guard:
            current = self._read(self._floor_path(envelope.publisher_id, envelope.release_scope))
            _assert_not_rollback(current, envelope)
            incoming = ReleaseFloor.from_envelope(envelope)
            if current != incoming:
                self._atomic_write(
                    self._floor_path(envelope.publisher_id, envelope.release_scope),
                    _canonical(incoming.as_dict()),
                )
                self.commits += 1
            pending = self._pending_path(envelope.publisher_id, envelope.release_scope)
            pending.unlink(missing_ok=True)
            _fsync_dir(self.pending_dir)

    def floor(self, publisher_id: str, release_scope: str) -> ReleaseFloor | None:
        with self._guard:
            return self._read(self._floor_path(publisher_id, release_scope))
