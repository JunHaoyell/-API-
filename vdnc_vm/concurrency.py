from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .artifacts import ArtifactDescriptor, ArtifactIntegrityError, ArtifactUnavailableError

try:  # POSIX advisory locks are available on macOS/Linux, the current research targets.
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover - explicit unsupported-platform boundary
    fcntl = None


class ArtifactCoordinationError(RuntimeError):
    """Base error for cross-request acquisition coordination."""


class ArtifactCoordinationUnavailableError(ArtifactCoordinationError):
    """Raised when the host cannot provide the required advisory file lock."""


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


@dataclass(frozen=True)
class AcquisitionLease:
    key: str
    waited: bool
    wait_seconds: float
    lock_path: str


_LOCAL_GUARD = threading.Lock()
_LOCAL_LOCKS: dict[str, threading.Lock] = {}


def _local_lock(path: str) -> threading.Lock:
    with _LOCAL_GUARD:
        lock = _LOCAL_LOCKS.get(path)
        if lock is None:
            lock = threading.Lock()
            _LOCAL_LOCKS[path] = lock
        return lock


@dataclass
class FileAcquisitionCoordinator:
    """Content-keyed single-flight coordinator for Experiment 031.

    A small persistent lock *file* is only the rendezvous inode. Lock ownership is
    the kernel advisory lock on its open file descriptor; the file's existence is
    never interpreted as ownership. On POSIX, the kernel releases ``flock`` when
    the process dies, so an abrupt leader crash does not leave a trusted stale-lock
    state behind.

    Locks are keyed by immutable acquisition identity (artifact id + final digest +
    size), not just artifact id and not a global mutex. Different versions may
    therefore acquire concurrently while identical content is single-flighted.
    """

    root: str | os.PathLike[str]
    lock_acquisitions: int = 0
    waited_acquisitions: int = 0
    total_wait_seconds: float = 0.0
    _root: Path = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if fcntl is None:
            raise ArtifactCoordinationUnavailableError(
                "Experiment-031 filesystem coordination currently requires POSIX flock"
            )
        self._root = Path(self.root)
        self.locks_dir.mkdir(parents=True, exist_ok=True)

    @property
    def locks_dir(self) -> Path:
        return self._root / "locks"

    @staticmethod
    def coordination_key(descriptor: ArtifactDescriptor) -> str:
        # Use the exact same acquisition identity as PersistentArtifactStore
        # committed/staging keys so recovery can probe the corresponding lease.
        identity = {
            "artifact_id": descriptor.artifact_id,
            "sha256": descriptor.sha256,
            "size_bytes": descriptor.size_bytes,
        }
        return hashlib.sha256(_canonical_json_bytes(identity)).hexdigest()

    def lock_path_for(self, descriptor: ArtifactDescriptor) -> Path:
        return self.locks_dir / f"{self.coordination_key(descriptor)}.lock"

    @contextmanager
    def hold(self, descriptor: ArtifactDescriptor) -> Iterator[AcquisitionLease]:
        path = self.lock_path_for(descriptor)
        path.parent.mkdir(parents=True, exist_ok=True)
        local = _local_lock(str(path.resolve()))
        start = time.monotonic()
        waited = False

        # flock alone is cross-process; the process-local lock makes thread
        # behavior deterministic across POSIX flock implementations.
        if not local.acquire(blocking=False):
            waited = True
            local.acquire()
        fd: int | None = None
        try:
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                waited = True
                fcntl.flock(fd, fcntl.LOCK_EX)
            elapsed = time.monotonic() - start
            self.lock_acquisitions += 1
            if waited:
                self.waited_acquisitions += 1
                self.total_wait_seconds += elapsed
            yield AcquisitionLease(
                key=self.coordination_key(descriptor),
                waited=waited,
                wait_seconds=elapsed,
                lock_path=str(path),
            )
        finally:
            if fd is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
            local.release()


@dataclass
class CoordinatedArtifactAcquirer:
    """Single-flight wrapper around an existing verified acquirer.

    The wrapper deliberately rechecks the committed cache *inside* the lease.
    That closes the classic check-then-download race: followers that observed a
    miss before waiting consume the leader's newly committed verified snapshot
    instead of reopening the source.
    """

    delegate: Any
    coordinator: FileAcquisitionCoordinator
    coordinated_calls: int = 0
    prelock_cache_hits: int = 0
    postlock_cache_hits: int = 0
    leader_downloads: int = 0
    follower_takeovers: int = 0

    @property
    def store(self) -> Any:
        return self.delegate.store

    def has_source(self, descriptor: ArtifactDescriptor) -> bool:
        return self.delegate.has_source(descriptor)

    def bind(self, descriptor: ArtifactDescriptor, source_id: str) -> None:
        self.delegate.bind(descriptor, source_id)

    def bind_resumable(self, descriptor: ArtifactDescriptor, source_id: str, plan: Any) -> None:
        self.delegate.bind_resumable(descriptor, source_id, plan)

    def acquire(self, descriptor: ArtifactDescriptor, *, force: bool = False):
        self.coordinated_calls += 1

        # Fast path: an already verified committed artifact requires no lock.
        if not force:
            try:
                snapshot = self.store.snapshot(descriptor)
            except (ArtifactUnavailableError, ArtifactIntegrityError):
                pass
            else:
                self.prelock_cache_hits += 1
                return snapshot

        before_downloads = int(getattr(self.delegate, "acquisition_calls", 0))
        with self.coordinator.hold(descriptor) as lease:
            # Mandatory lock-internal recheck. Even when a caller arrived from a
            # stale pre-lock "missing/corrupt" observation, a completed leader
            # now has publication authority and must be reused.
            try:
                snapshot = self.store.snapshot(descriptor)
            except (ArtifactUnavailableError, ArtifactIntegrityError):
                snapshot = None
            if snapshot is not None:
                self.postlock_cache_hits += 1
                return snapshot

            # Nobody has published valid content. The current lease holder is the
            # only process allowed to open the source for this content identity.
            if lease.waited:
                self.follower_takeovers += 1
            result = self.delegate.acquire(descriptor, force=True)
            after_downloads = int(getattr(self.delegate, "acquisition_calls", before_downloads))
            if after_downloads > before_downloads:
                self.leader_downloads += 1
            return result

    def __getattr__(self, name: str) -> Any:
        # Preserve instrumentation/source APIs of VerifiedArtifactAcquirer and
        # VerifiedHttpArtifactAcquirer without duplicating them here.
        return getattr(self.delegate, name)
