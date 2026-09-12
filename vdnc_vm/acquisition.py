from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator

from .artifacts import (
    ArtifactDescriptor,
    ArtifactIntegrityError,
    ArtifactSnapshot,
    ArtifactStore,
    ArtifactUnavailableError,
)


class ArtifactAcquisitionError(RuntimeError):
    """Base error for untrusted artifact acquisition."""


class ArtifactSourceUnavailableError(ArtifactAcquisitionError):
    """Raised when no source is configured or a configured source cannot be opened."""


class ArtifactAcquisitionInterruptedError(ArtifactAcquisitionError):
    """Raised when a source stops with an error before a complete artifact is received."""


class ArtifactAcquisitionIntegrityError(ArtifactAcquisitionError):
    """Raised when downloaded bytes do not match bound acquisition metadata."""


class ArtifactChunkPlanError(ArtifactAcquisitionError):
    """Raised when resumable chunk metadata is malformed or bound to another artifact."""


ArtifactStreamFactory = Callable[[], Iterable[bytes]]
ArtifactRangeStreamFactory = Callable[[int], Iterable[bytes]]


@dataclass(frozen=True)
class ArtifactChunkPlan:
    """Content-bound fixed-size chunk plan for safe resumable acquisition.

    Chunk hashes are trusted metadata only when the plan itself is supplied by
    the trusted runtime/application boundary.  The plan is bound to the final
    ArtifactDescriptor and does not replace final whole-artifact verification.
    """

    artifact_id: str
    artifact_sha256: str
    artifact_size_bytes: int
    chunk_size: int
    chunk_sha256: tuple[str, ...]
    chunk_plan_version: str = "1"

    @classmethod
    def from_bytes(
        cls, descriptor: ArtifactDescriptor, payload: bytes, *, chunk_size: int
    ) -> "ArtifactChunkPlan":
        descriptor.verify(payload)
        if type(chunk_size) is not int or chunk_size <= 0:
            raise ArtifactChunkPlanError("chunk_size must be a positive integer")
        hashes = tuple(
            "sha256:" + hashlib.sha256(payload[offset: offset + chunk_size]).hexdigest()
            for offset in range(0, len(payload), chunk_size)
        )
        # Empty artifacts have zero chunks; they remain legal because their
        # whole-artifact descriptor still authenticates the empty payload.
        return cls(
            artifact_id=descriptor.artifact_id,
            artifact_sha256=descriptor.sha256,
            artifact_size_bytes=descriptor.size_bytes,
            chunk_size=chunk_size,
            chunk_sha256=hashes,
        )

    def assert_descriptor(self, descriptor: ArtifactDescriptor) -> None:
        if (
            self.artifact_id != descriptor.artifact_id
            or self.artifact_sha256 != descriptor.sha256
            or self.artifact_size_bytes != descriptor.size_bytes
        ):
            raise ArtifactChunkPlanError(
                "chunk plan is bound to a different artifact descriptor"
            )
        expected_count = (
            0 if descriptor.size_bytes == 0
            else (descriptor.size_bytes + self.chunk_size - 1) // self.chunk_size
        )
        if len(self.chunk_sha256) != expected_count:
            raise ArtifactChunkPlanError(
                f"chunk plan count mismatch: expected {expected_count}, got {len(self.chunk_sha256)}"
            )

    def expected_chunk_size(self, index: int) -> int:
        if index < 0 or index >= len(self.chunk_sha256):
            raise ArtifactChunkPlanError(f"chunk index {index} is out of range")
        start = index * self.chunk_size
        return min(self.chunk_size, self.artifact_size_bytes - start)

    def verify_chunk(self, index: int, chunk: bytes) -> None:
        if not isinstance(chunk, bytes):
            raise ArtifactAcquisitionIntegrityError("resumable artifact chunk must be bytes")
        expected_size = self.expected_chunk_size(index)
        if len(chunk) != expected_size:
            raise ArtifactAcquisitionIntegrityError(
                f"chunk {index} size mismatch: expected {expected_size}, got {len(chunk)}"
            )
        actual = "sha256:" + hashlib.sha256(chunk).hexdigest()
        if actual != self.chunk_sha256[index]:
            raise ArtifactAcquisitionIntegrityError(
                f"chunk {index} digest mismatch: expected {self.chunk_sha256[index]}, got {actual}"
            )

    def as_dict(self) -> dict[str, object]:
        return {
            "chunk_plan_version": self.chunk_plan_version,
            "artifact_id": self.artifact_id,
            "artifact_sha256": self.artifact_sha256,
            "artifact_size_bytes": self.artifact_size_bytes,
            "chunk_size": self.chunk_size,
            "chunk_sha256": list(self.chunk_sha256),
        }

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(canonical).hexdigest()


@dataclass
class ArtifactSourceRegistry:
    """Registry of untrusted byte streams, optionally supporting range resumes."""

    sources: dict[str, ArtifactStreamFactory] = field(default_factory=dict)
    range_sources: dict[str, ArtifactRangeStreamFactory] = field(default_factory=dict)
    open_calls: int = 0
    range_open_calls: int = 0
    requested_offsets: list[int] = field(default_factory=list)

    def register(self, source_id: str, factory: ArtifactStreamFactory) -> None:
        if not isinstance(source_id, str) or not source_id.strip():
            raise ArtifactSourceUnavailableError("source_id must be a non-empty string")
        if source_id in self.sources:
            raise ArtifactSourceUnavailableError(f"artifact source {source_id!r} is already registered")
        if not callable(factory):
            raise ArtifactSourceUnavailableError("artifact source factory must be callable")
        self.sources[source_id] = factory

    def register_range(self, source_id: str, factory: ArtifactRangeStreamFactory) -> None:
        if not isinstance(source_id, str) or not source_id.strip():
            raise ArtifactSourceUnavailableError("source_id must be a non-empty string")
        if source_id in self.sources or source_id in self.range_sources:
            raise ArtifactSourceUnavailableError(f"artifact source {source_id!r} is already registered")
        if not callable(factory):
            raise ArtifactSourceUnavailableError("artifact range source factory must be callable")
        self.range_sources[source_id] = factory

        def zero_factory() -> Iterable[bytes]:
            return factory(0)

        self.sources[source_id] = zero_factory

    def register_bytes(self, source_id: str, payload: bytes, *, chunk_size: int = 64 * 1024) -> None:
        if not isinstance(payload, bytes):
            raise ArtifactSourceUnavailableError("source payload must be bytes")
        if type(chunk_size) is not int or chunk_size <= 0:
            raise ArtifactSourceUnavailableError("chunk_size must be a positive integer")
        frozen = bytes(payload)

        def range_factory(offset: int) -> Iterator[bytes]:
            if type(offset) is not int or offset < 0 or offset > len(frozen):
                raise ArtifactSourceUnavailableError("range offset is outside source payload")
            for position in range(offset, len(frozen), chunk_size):
                yield frozen[position: position + chunk_size]

        self.register_range(source_id, range_factory)

    def open(self, source_id: str) -> Iterable[bytes]:
        try:
            factory = self.sources[source_id]
        except KeyError as exc:
            raise ArtifactSourceUnavailableError(
                f"artifact source {source_id!r} is not configured"
            ) from exc
        self.open_calls += 1
        try:
            return factory()
        except Exception as exc:
            raise ArtifactSourceUnavailableError(
                f"artifact source {source_id!r} could not be opened: {exc}"
            ) from exc

    def supports_range(self, source_id: str) -> bool:
        return source_id in self.range_sources

    def open_from(self, source_id: str, offset: int) -> Iterable[bytes]:
        try:
            factory = self.range_sources[source_id]
        except KeyError as exc:
            raise ArtifactSourceUnavailableError(
                f"artifact source {source_id!r} does not support resumable range reads"
            ) from exc
        if type(offset) is not int or offset < 0:
            raise ArtifactSourceUnavailableError("range offset must be a non-negative integer")
        self.open_calls += 1
        self.range_open_calls += 1
        self.requested_offsets.append(offset)
        try:
            return factory(offset)
        except Exception as exc:
            raise ArtifactSourceUnavailableError(
                f"artifact source {source_id!r} range could not be opened at {offset}: {exc}"
            ) from exc


@dataclass
class VerifiedArtifactAcquirer:
    """Verified acquisition with atomic publication and optional safe resume."""

    store: ArtifactStore
    sources: ArtifactSourceRegistry
    locations: dict[str, str] = field(default_factory=dict)
    chunk_plans: dict[str, ArtifactChunkPlan] = field(default_factory=dict)
    acquisition_calls: int = 0
    chunks_received: int = 0
    bytes_received: int = 0
    commits: int = 0
    aborts: int = 0
    cache_hits: int = 0
    resumed_acquisitions: int = 0
    reused_verified_chunks: int = 0
    verified_chunks: int = 0
    resume_resets: int = 0

    @staticmethod
    def location_key(descriptor: ArtifactDescriptor) -> str:
        return f"{descriptor.artifact_id}|{descriptor.sha256}|{descriptor.size_bytes}"

    def bind(self, descriptor: ArtifactDescriptor, source_id: str) -> None:
        if source_id not in self.sources.sources:
            raise ArtifactSourceUnavailableError(
                f"cannot bind unknown artifact source {source_id!r}"
            )
        self.locations[self.location_key(descriptor)] = source_id

    def bind_resumable(
        self, descriptor: ArtifactDescriptor, source_id: str, plan: ArtifactChunkPlan
    ) -> None:
        plan.assert_descriptor(descriptor)
        if not self.sources.supports_range(source_id):
            raise ArtifactSourceUnavailableError(
                f"artifact source {source_id!r} does not support resumable range reads"
            )
        self.bind(descriptor, source_id)
        self.chunk_plans[self.location_key(descriptor)] = plan

    def has_source(self, descriptor: ArtifactDescriptor) -> bool:
        return self.location_key(descriptor) in self.locations

    def has_resumable_plan(self, descriptor: ArtifactDescriptor) -> bool:
        return self.location_key(descriptor) in self.chunk_plans

    def acquire(self, descriptor: ArtifactDescriptor, *, force: bool = False) -> ArtifactSnapshot:
        if not force:
            try:
                snapshot = self.store.snapshot(descriptor)
            except (ArtifactUnavailableError, ArtifactIntegrityError):
                pass
            else:
                self.cache_hits += 1
                return snapshot

        key = self.location_key(descriptor)
        try:
            source_id = self.locations[key]
        except KeyError as exc:
            raise ArtifactSourceUnavailableError(
                f"no acquisition source is bound for artifact {descriptor.artifact_id!r}"
            ) from exc

        plan = self.chunk_plans.get(key)
        if plan is not None:
            return self._acquire_resumable(descriptor, source_id, plan)
        return self._acquire_atomic_stream(descriptor, source_id)

    def _acquire_atomic_stream(
        self, descriptor: ArtifactDescriptor, source_id: str
    ) -> ArtifactSnapshot:
        self.acquisition_calls += 1
        token = self.store.begin_staging(descriptor)
        committed = False
        try:
            try:
                stream = self.sources.open(source_id)
                for chunk in stream:
                    if not isinstance(chunk, bytes):
                        raise ArtifactAcquisitionInterruptedError(
                            f"artifact source {source_id!r} yielded a non-bytes chunk"
                        )
                    self.store.append_staging(token, chunk)
                    self.chunks_received += 1
                    self.bytes_received += len(chunk)
                    if self.store.staged_size(token) > descriptor.size_bytes:
                        raise ArtifactAcquisitionIntegrityError(
                            f"artifact {descriptor.artifact_id!r} exceeded expected size "
                            f"{descriptor.size_bytes} during acquisition"
                        )
            except ArtifactAcquisitionError:
                raise
            except Exception as exc:
                raise ArtifactAcquisitionInterruptedError(
                    f"artifact {descriptor.artifact_id!r} acquisition was interrupted: {exc}"
                ) from exc

            try:
                self.store.commit_staging(token, descriptor)
            except ArtifactIntegrityError as exc:
                raise ArtifactAcquisitionIntegrityError(str(exc)) from exc
            committed = True
            self.commits += 1
            return self.store.snapshot(descriptor)
        finally:
            if not committed and self.store.has_staging(token):
                self.store.abort_staging(token)
                self.aborts += 1

    def _acquire_resumable(
        self,
        descriptor: ArtifactDescriptor,
        source_id: str,
        plan: ArtifactChunkPlan,
    ) -> ArtifactSnapshot:
        plan.assert_descriptor(descriptor)
        self.acquisition_calls += 1
        resume_key = self.store.begin_resume(descriptor, plan.digest)

        # Revalidate every persisted chunk before trusting it for a new process/
        # acquisition attempt. Corrupted local resume state is discarded and the
        # transfer restarts at byte zero.
        stored = self.store.resume_chunks_snapshot(resume_key)
        try:
            for index, chunk in enumerate(stored):
                plan.verify_chunk(index, chunk)
        except (ArtifactAcquisitionIntegrityError, ArtifactChunkPlanError):
            self.store.clear_resume(resume_key)
            self.resume_resets += 1
            resume_key = self.store.begin_resume(descriptor, plan.digest)
            stored = ()

        if len(stored) > len(plan.chunk_sha256):
            self.store.clear_resume(resume_key)
            self.resume_resets += 1
            raise ArtifactAcquisitionIntegrityError("resume checkpoint contains too many chunks")

        reused = len(stored)
        if reused:
            self.resumed_acquisitions += 1
            self.reused_verified_chunks += reused
        offset = sum(len(chunk) for chunk in stored)
        if offset > descriptor.size_bytes:
            self.store.clear_resume(resume_key)
            self.resume_resets += 1
            raise ArtifactAcquisitionIntegrityError("resume checkpoint exceeds artifact size")

        next_index = reused
        buffer = bytearray()
        try:
            stream = self.sources.open_from(source_id, offset)
            for piece in stream:
                if not isinstance(piece, bytes):
                    raise ArtifactAcquisitionInterruptedError(
                        f"artifact source {source_id!r} yielded a non-bytes chunk"
                    )
                self.chunks_received += 1
                self.bytes_received += len(piece)
                buffer.extend(piece)

                while next_index < len(plan.chunk_sha256):
                    needed = plan.expected_chunk_size(next_index)
                    if len(buffer) < needed:
                        break
                    chunk = bytes(buffer[:needed])
                    del buffer[:needed]
                    plan.verify_chunk(next_index, chunk)
                    self.store.append_resume_chunk(resume_key, chunk)
                    self.verified_chunks += 1
                    next_index += 1

                if next_index == len(plan.chunk_sha256) and buffer:
                    self.store.clear_resume(resume_key)
                    self.resume_resets += 1
                    raise ArtifactAcquisitionIntegrityError(
                        f"artifact {descriptor.artifact_id!r} exceeded expected size during resume"
                    )
        except ArtifactAcquisitionIntegrityError:
            # A content mismatch means the checkpoint/source combination cannot
            # be trusted. Clear it so a future attempt cannot inherit mixed data.
            self.store.clear_resume(resume_key)
            self.resume_resets += 1
            raise
        except ArtifactAcquisitionError:
            # Availability/interruption preserves already *verified* complete
            # chunks for the next attempt.
            raise
        except Exception as exc:
            raise ArtifactAcquisitionInterruptedError(
                f"artifact {descriptor.artifact_id!r} acquisition was interrupted: {exc}"
            ) from exc

        if next_index != len(plan.chunk_sha256) or buffer:
            # A clean EOF before completion is still an interrupted transfer.
            raise ArtifactAcquisitionInterruptedError(
                f"artifact {descriptor.artifact_id!r} acquisition ended at byte "
                f"{self.store.resume_size(resume_key) + len(buffer)} of {descriptor.size_bytes}"
            )

        # Final whole-file digest remains mandatory even after all per-chunk
        # digests pass. Only then publish atomically to the executable cache.
        assembled = b"".join(self.store.resume_chunks_snapshot(resume_key))
        try:
            descriptor.verify(assembled)
        except ArtifactIntegrityError as exc:
            self.store.clear_resume(resume_key)
            self.resume_resets += 1
            raise ArtifactAcquisitionIntegrityError(str(exc)) from exc

        token = self.store.begin_staging(descriptor)
        committed = False
        try:
            self.store.append_staging(token, assembled)
            self.store.commit_staging(token, descriptor)
            committed = True
            self.commits += 1
            self.store.clear_resume(resume_key)
            return self.store.snapshot(descriptor)
        finally:
            if not committed and self.store.has_staging(token):
                self.store.abort_staging(token)
                self.aborts += 1
