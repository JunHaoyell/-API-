from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

try:
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover
    fcntl = None

from .implementation_manifests import ImplementationManifest


class BundlePublicationError(RuntimeError):
    """Raised when an implementation bundle cannot be published safely."""


CrashHook = Callable[[str], None]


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


def _digest_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class BundleReceipt:
    """Durable publication record for one exact ImplementationManifest generation.

    Experiment 026 already cryptographically binds every artifact descriptor into
    the ImplementationManifest.  Experiment 032 therefore uses that digest as the
    bundle-generation identity instead of inventing a second artifact manifest.
    """

    bundle_id: str
    implementation_manifest_sha256: str
    artifact_sha256: tuple[str, ...]
    receipt_version: str = "1"

    @classmethod
    def from_implementation(cls, implementation: ImplementationManifest) -> "BundleReceipt":
        return cls(
            bundle_id=implementation.implementation_id,
            implementation_manifest_sha256=implementation.digest,
            artifact_sha256=tuple(item.sha256 for item in implementation.artifacts),
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "receipt_version": self.receipt_version,
            "bundle_id": self.bundle_id,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
            "artifact_sha256": list(self.artifact_sha256),
        }

    @property
    def digest(self) -> str:
        return _digest_bytes(_canonical(self.as_dict()))


@dataclass(frozen=True)
class BundleLease:
    waited: bool
    wait_seconds: float


@dataclass
class BundlePublicationRegistry:
    """In-memory atomic generation publication used by the default prototype VM."""

    active: dict[str, BundleReceipt] = field(default_factory=dict)
    publication_calls: int = 0
    active_reuses: int = 0
    waited_publications: int = 0
    _guard: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _locks: dict[str, threading.Lock] = field(default_factory=dict, repr=False)

    def _lock_for(self, bundle_id: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(bundle_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[bundle_id] = lock
            return lock

    @contextmanager
    def hold(self, implementation: ImplementationManifest) -> Iterator[BundleLease]:
        lock = self._lock_for(implementation.implementation_id)
        start = time.monotonic(); waited = False
        if not lock.acquire(blocking=False):
            waited = True; lock.acquire()
        try:
            if waited:
                self.waited_publications += 1
            yield BundleLease(waited=waited, wait_seconds=time.monotonic() - start)
        finally:
            lock.release()

    def is_active(self, implementation: ImplementationManifest) -> bool:
        current = self.active.get(implementation.implementation_id)
        expected = BundleReceipt.from_implementation(implementation)
        ok = current == expected
        if ok:
            self.active_reuses += 1
        return ok

    def active_generation(self, bundle_id: str) -> str | None:
        receipt = self.active.get(bundle_id)
        return None if receipt is None else receipt.implementation_manifest_sha256

    def publish(self, implementation: ImplementationManifest) -> BundleReceipt:
        receipt = BundleReceipt.from_implementation(implementation)
        self.active[implementation.implementation_id] = receipt
        self.publication_calls += 1
        return receipt


@dataclass
class PersistentBundlePublicationStore:
    """Crash-safe all-or-nothing implementation-generation publication.

    Artifacts remain content-addressed cache entries.  Publication authority is a
    separate atomic pointer under ``bundles/active``.  A generation receipt is
    fsynced before the active pointer can reference it.  Therefore a crash before
    pointer replacement leaves the previous generation active; a crash after the
    replacement exposes a complete receipt whose artifact identities are already
    bound by the ImplementationManifest digest.
    """

    root: str | os.PathLike[str]
    crash_hook: CrashHook | None = None
    publication_calls: int = 0
    active_reuses: int = 0
    waited_publications: int = 0
    _root: Path = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if fcntl is None:
            raise BundlePublicationError("persistent bundle publication requires POSIX flock")
        self._root = Path(self.root)
        self.generations_dir.mkdir(parents=True, exist_ok=True)
        self.active_dir.mkdir(parents=True, exist_ok=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        self._recover_temps()

    @property
    def base_dir(self) -> Path:
        return self._root / "bundles"

    @property
    def generations_dir(self) -> Path:
        return self.base_dir / "generations"

    @property
    def active_dir(self) -> Path:
        return self.base_dir / "active"

    @property
    def locks_dir(self) -> Path:
        return self.base_dir / "locks"

    @staticmethod
    def _bundle_key(bundle_id: str) -> str:
        return hashlib.sha256(bundle_id.encode("utf-8")).hexdigest()

    @staticmethod
    def _generation_key(implementation: ImplementationManifest) -> str:
        return implementation.digest.split(":", 1)[1]

    def _generation_path(self, implementation: ImplementationManifest) -> Path:
        return self.generations_dir / self._bundle_key(implementation.implementation_id) / f"{self._generation_key(implementation)}.json"

    def _active_path(self, bundle_id: str) -> Path:
        return self.active_dir / f"{self._bundle_key(bundle_id)}.json"

    def _recover_temps(self) -> None:
        for directory in (self.generations_dir, self.active_dir):
            for temp in directory.rglob(".*.tmp.*"):
                if temp.is_file():
                    temp.unlink(missing_ok=True)

    def _atomic_write(self, path: Path, payload: bytes, hook_prefix: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
        with open(temp, "wb") as fh:
            fh.write(payload); fh.flush(); os.fsync(fh.fileno())
        if self.crash_hook is not None:
            self.crash_hook(f"{hook_prefix}:after_temp_fsync")
        os.replace(temp, path); _fsync_dir(path.parent)
        if self.crash_hook is not None:
            self.crash_hook(f"{hook_prefix}:after_replace")

    @contextmanager
    def hold(self, implementation: ImplementationManifest) -> Iterator[BundleLease]:
        path = self.locks_dir / f"{self._bundle_key(implementation.implementation_id)}.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        start = time.monotonic(); waited = False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                waited = True; fcntl.flock(fd, fcntl.LOCK_EX)
            if waited:
                self.waited_publications += 1
            yield BundleLease(waited=waited, wait_seconds=time.monotonic() - start)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)

    def _read_receipt(self, path: Path) -> BundleReceipt | None:
        try:
            raw = json.loads(path.read_text("utf-8"))
            if not isinstance(raw, dict) or set(raw) != {
                "receipt_version", "bundle_id", "implementation_manifest_sha256", "artifact_sha256"
            }:
                return None
            if raw["receipt_version"] != "1" or not isinstance(raw["bundle_id"], str) or not isinstance(raw["implementation_manifest_sha256"], str):
                return None
            artifacts = raw["artifact_sha256"]
            if not isinstance(artifacts, list) or not all(isinstance(x, str) for x in artifacts):
                return None
            return BundleReceipt(
                bundle_id=raw["bundle_id"],
                implementation_manifest_sha256=raw["implementation_manifest_sha256"],
                artifact_sha256=tuple(artifacts),
            )
        except Exception:
            return None

    def is_active(self, implementation: ImplementationManifest) -> bool:
        active_path = self._active_path(implementation.implementation_id)
        try:
            pointer = json.loads(active_path.read_text("utf-8"))
        except Exception:
            return False
        if not isinstance(pointer, dict) or set(pointer) != {"bundle_id", "generation", "receipt_sha256"}:
            return False
        if pointer.get("bundle_id") != implementation.implementation_id or pointer.get("generation") != implementation.digest:
            return False
        receipt_path = self._generation_path(implementation)
        receipt = self._read_receipt(receipt_path)
        expected = BundleReceipt.from_implementation(implementation)
        if receipt != expected or pointer.get("receipt_sha256") != expected.digest:
            return False
        self.active_reuses += 1
        return True

    def active_generation(self, bundle_id: str) -> str | None:
        try:
            raw = json.loads(self._active_path(bundle_id).read_text("utf-8"))
        except Exception:
            return None
        if not isinstance(raw, dict) or raw.get("bundle_id") != bundle_id:
            return None
        generation = raw.get("generation")
        return generation if isinstance(generation, str) else None

    def publish(self, implementation: ImplementationManifest) -> BundleReceipt:
        receipt = BundleReceipt.from_implementation(implementation)
        receipt_path = self._generation_path(implementation)
        self._atomic_write(receipt_path, _canonical(receipt.as_dict()), "bundle_generation")
        if self.crash_hook is not None:
            self.crash_hook("bundle:after_generation_durable")
        pointer = {
            "bundle_id": implementation.implementation_id,
            "generation": implementation.digest,
            "receipt_sha256": receipt.digest,
        }
        self._atomic_write(self._active_path(implementation.implementation_id), _canonical(pointer), "bundle_active")
        self.publication_calls += 1
        return receipt
