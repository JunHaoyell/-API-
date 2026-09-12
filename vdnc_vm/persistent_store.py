from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

try:
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover
    fcntl = None

from .cache_attestation import CacheAttestationStore

from .artifacts import (
    ArtifactDescriptor,
    ArtifactError,
    ArtifactIntegrityError,
    ArtifactSnapshot,
    ArtifactFileSnapshot,
    ArtifactUnavailableError,
)


CrashHook = Callable[[str], None]


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _fsync_directory(path: Path) -> None:
    """Best-effort directory fsync for durable rename metadata on POSIX."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except (AttributeError, OSError):
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: Path, payload: bytes, *, hook: CrashHook | None = None,
                  hook_prefix: str = "atomic") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
    with open(temp, "wb") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    if hook is not None:
        hook(f"{hook_prefix}:after_temp_fsync")
    os.replace(temp, path)
    _fsync_directory(path.parent)
    if hook is not None:
        hook(f"{hook_prefix}:after_replace")


@dataclass
class PersistentArtifactStore:
    """Crash-safe filesystem-backed artifact cache for experiment 029.

    Only files under ``committed/`` are executable. ``staging/`` and ``resume/``
    are durable work areas, but ``snapshot()`` never consults them. Publication
    is one atomic ``os.replace`` after full descriptor verification and fsync.

    The optional crash hook exists only for deterministic fault-injection tests;
    production callers normally leave it unset.
    """

    root: str | os.PathLike[str]
    crash_hook: CrashHook | None = None
    recovery_cleanup_count: int = 0
    durable_commits: int = 0
    durable_resume_chunks: int = 0
    staging_counter: int = 0
    enable_cache_attestation: bool = False
    cache_attestations: CacheAttestationStore | None = field(default=None, init=False, repr=False)
    _root: Path = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._root = Path(self.root)
        self.committed_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.resume_dir.mkdir(parents=True, exist_ok=True)
        if self.enable_cache_attestation:
            self.cache_attestations = CacheAttestationStore(self._root / "attestation")
        self._recover_orphans()

    @property
    def committed_dir(self) -> Path:
        return self._root / "committed"

    @property
    def staging_dir(self) -> Path:
        return self._root / "staging"

    @property
    def resume_dir(self) -> Path:
        return self._root / "resume"

    @staticmethod
    def _descriptor_key(descriptor: ArtifactDescriptor) -> str:
        identity = _canonical_json_bytes({
            "artifact_id": descriptor.artifact_id,
            "sha256": descriptor.sha256,
            "size_bytes": descriptor.size_bytes,
        })
        return hashlib.sha256(identity).hexdigest()

    @classmethod
    def _resume_key_material(
        cls, descriptor: ArtifactDescriptor, chunk_plan_digest: str
    ) -> tuple[str, dict[str, object]]:
        binding: dict[str, object] = {
            "artifact_id": descriptor.artifact_id,
            "artifact_sha256": descriptor.sha256,
            "artifact_size_bytes": descriptor.size_bytes,
            "chunk_plan_digest": chunk_plan_digest,
        }
        descriptor_key = cls._descriptor_key(descriptor)
        binding_digest = hashlib.sha256(_canonical_json_bytes(binding)).hexdigest()
        # Prefix the resume directory with the same immutable descriptor key used
        # by the acquisition lease. Recovery can therefore identify a live writer
        # even before binding.json has finished its atomic publication.
        return f"{descriptor_key}.{binding_digest}", binding

    def _committed_path(self, descriptor: ArtifactDescriptor) -> Path:
        return self.committed_dir / f"{self._descriptor_key(descriptor)}.bin"

    def _coordination_lock_active(self, descriptor_key: str) -> bool:
        """Return True only when another process currently holds the 031 lease.

        Lock-file existence is not ownership. We probe the kernel advisory lock;
        if it can be acquired immediately, the rendezvous file is stale/idle.
        """
        if fcntl is None:
            return False
        path = self._root / "locks" / f"{descriptor_key}.lock"
        if not path.is_file():
            return False
        fd = os.open(path, os.O_RDWR)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
                return False
        finally:
            os.close(fd)

    @staticmethod
    def _staging_descriptor_key(name: str) -> str | None:
        # Experiment 031 staging token: stage-<64hex descriptor key>-<pid>-...
        parts = name.split("-", 3)
        if len(parts) >= 3 and parts[0] == "stage" and len(parts[1]) == 64:
            try:
                int(parts[1], 16)
            except ValueError:
                return None
            return parts[1]
        return None

    @staticmethod
    def _committed_temp_descriptor_key(name: str) -> str | None:
        # .<64hex>.bin.tmp.<uuid>
        if not name.startswith(".") or ".bin.tmp." not in name:
            return None
        key = name[1:].split(".bin.tmp.", 1)[0]
        if len(key) != 64:
            return None
        try:
            int(key, 16)
        except ValueError:
            return None
        return key

    @staticmethod
    def _resume_descriptor_key(name: str) -> str | None:
        # <64hex descriptor key>.<64hex resume-binding digest>
        parts = name.split(".", 1)
        if len(parts) != 2 or len(parts[0]) != 64 or len(parts[1]) != 64:
            return None
        try:
            int(parts[0], 16); int(parts[1], 16)
        except ValueError:
            return None
        return parts[0]

    @staticmethod
    def _resume_binding_digest_from_name(name: str) -> str | None:
        parts = name.split(".", 1)
        if len(parts) != 2 or len(parts[1]) != 64:
            return None
        try:
            int(parts[1], 16)
        except ValueError:
            return None
        return parts[1]

    def _recover_orphans(self) -> None:
        # Staging is never executable and the non-resumable path has no trusted
        # checkpoint semantics. Remove it after an unclean shutdown.
        for child in list(self.staging_dir.iterdir()):
            key = self._staging_descriptor_key(child.name) if child.is_dir() else None
            if key is not None and self._coordination_lock_active(key):
                # Another process is actively acquiring this exact content. A
                # concurrent store opener must not misclassify live staging as
                # crash residue.
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            self.recovery_cleanup_count += 1

        # Atomic-write temporaries are never publication authority, but a live
        # coordinated writer may currently be between fsync and replace. Preserve
        # that writer's temp until its lease is released.
        for directory in (self.committed_dir, self.resume_dir):
            for temp in directory.rglob(".*.tmp.*"):
                if not temp.is_file():
                    continue
                if directory == self.committed_dir:
                    key = self._committed_temp_descriptor_key(temp.name)
                else:
                    try:
                        checkpoint_name = temp.relative_to(self.resume_dir).parts[0]
                    except Exception:
                        checkpoint_name = ""
                    key = self._resume_descriptor_key(checkpoint_name)
                if key is not None and self._coordination_lock_active(key):
                    continue
                temp.unlink(missing_ok=True)
                self.recovery_cleanup_count += 1

        # A resume directory is reusable only if its durable binding is complete,
        # canonical, and hashes back to the directory key. Torn/corrupted binding
        # metadata is discarded rather than interpreted as a trusted offset.
        for checkpoint in list(self.resume_dir.iterdir()):
            if not checkpoint.is_dir():
                continue
            descriptor_key = self._resume_descriptor_key(checkpoint.name)
            if descriptor_key is not None and self._coordination_lock_active(descriptor_key):
                # A live leader may be between checkpoint mkdir, binding fsync,
                # chunk fsync and rename. Defer recovery until the lease is free.
                continue
            binding_path = checkpoint / "binding.json"
            valid = False
            try:
                binding = json.loads(binding_path.read_text("utf-8"))
                required = {
                    "artifact_id", "artifact_sha256", "artifact_size_bytes",
                    "chunk_plan_digest",
                }
                binding_digest = self._resume_binding_digest_from_name(checkpoint.name)
                valid = (
                    isinstance(binding, dict)
                    and set(binding) == required
                    and isinstance(binding["artifact_id"], str)
                    and isinstance(binding["artifact_sha256"], str)
                    and type(binding["artifact_size_bytes"]) is int
                    and isinstance(binding["chunk_plan_digest"], str)
                    and binding_digest is not None
                    and hashlib.sha256(_canonical_json_bytes(binding)).hexdigest()
                    == binding_digest
                )
                if valid:
                    paths = sorted(checkpoint.glob("chunk-*.bin"))
                    expected = [
                        checkpoint / f"chunk-{i:08d}.bin" for i in range(len(paths))
                    ]
                    valid = paths == expected
            except Exception:
                valid = False
            if not valid:
                shutil.rmtree(checkpoint, ignore_errors=True)
                self.recovery_cleanup_count += 1
        _fsync_directory(self.resume_dir)

    def install(self, descriptor: ArtifactDescriptor, payload: bytes) -> None:
        descriptor.verify(payload)
        final = self._committed_path(descriptor)
        if final.exists():
            raise ArtifactError(f"artifact {descriptor.artifact_id!r} is already installed")
        _atomic_write(final, bytes(payload), hook=self.crash_hook, hook_prefix="install")
        self.durable_commits += 1

    def snapshot(self, descriptor: ArtifactDescriptor) -> ArtifactSnapshot:
        final = self._committed_path(descriptor)
        if not final.is_file():
            raise ArtifactUnavailableError(
                f"artifact {descriptor.artifact_id!r} is not installed"
            )
        payload = final.read_bytes()
        descriptor.verify(payload)
        return ArtifactSnapshot(descriptor=descriptor, payload=payload)

    def file_snapshot(self, descriptor: ArtifactDescriptor) -> ArtifactFileSnapshot:
        """Verify a committed artifact without materializing it into Python bytes.

        The returned reference is suitable for Experiment 042 worker handoff. The
        child independently checks stat identity and digest before execution.
        """
        final = self._committed_path(descriptor)
        if not final.is_file():
            raise ArtifactUnavailableError(
                f"artifact {descriptor.artifact_id!r} is not installed"
            )
        stat = final.stat()
        if stat.st_size != descriptor.size_bytes:
            raise ArtifactIntegrityError(
                f"artifact {descriptor.artifact_id!r} size mismatch: "
                f"expected {descriptor.size_bytes}, got {stat.st_size}"
            )
        digest = hashlib.sha256()
        with open(final, "rb", buffering=0) as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        actual = "sha256:" + digest.hexdigest()
        if actual != descriptor.sha256:
            raise ArtifactIntegrityError(
                f"artifact {descriptor.artifact_id!r} digest mismatch: "
                f"expected {descriptor.sha256}, got {actual}"
            )
        return ArtifactFileSnapshot(
            descriptor=descriptor,
            path=str(final.resolve()),
            device=int(stat.st_dev),
            inode=int(stat.st_ino),
            size_bytes=int(stat.st_size),
        )

    def attested_file_snapshot(self, descriptor: ArtifactDescriptor) -> ArtifactFileSnapshot:
        """Return a file snapshot using a host-authenticated warm-cache attestation.

        A missing, stale, or malformed attestation never authorizes bytes.  It only
        forces one complete descriptor hash and then refreshes the locally MACed
        stat binding.  A valid unchanged binding avoids re-reading a multi-GB model
        on every worker launch.  The attestation key remains host-only.
        """
        if self.cache_attestations is None:
            raise ArtifactError("cache attestation is not enabled for this store")
        final = self._committed_path(descriptor)
        if not final.is_file():
            raise ArtifactUnavailableError(
                f"artifact {descriptor.artifact_id!r} is not installed"
            )
        attestation = self.cache_attestations.load(descriptor, final)
        if attestation is None:
            stat = final.stat()
            if stat.st_size != descriptor.size_bytes:
                raise ArtifactIntegrityError(
                    f"artifact {descriptor.artifact_id!r} size mismatch: "
                    f"expected {descriptor.size_bytes}, got {stat.st_size}"
                )
            digest = hashlib.sha256()
            hashed = 0
            with open(final, "rb", buffering=0) as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    hashed += len(chunk)
                    digest.update(chunk)
            self.cache_attestations.note_full_hash(hashed)
            actual = "sha256:" + digest.hexdigest()
            if actual != descriptor.sha256:
                raise ArtifactIntegrityError(
                    f"artifact {descriptor.artifact_id!r} digest mismatch: "
                    f"expected {descriptor.sha256}, got {actual}"
                )
            attestation = self.cache_attestations.create(descriptor, final)
        return ArtifactFileSnapshot(
            descriptor=descriptor,
            path=str(final.resolve()),
            device=attestation.device,
            inode=attestation.inode,
            size_bytes=attestation.size_bytes,
            verification_mode="attested",
            mtime_ns=attestation.mtime_ns,
            ctime_ns=attestation.ctime_ns,
            attestation_digest=attestation.digest,
        )

    def begin_staging(self, descriptor: ArtifactDescriptor) -> str:
        self.staging_counter += 1
        token = f"stage-{self._descriptor_key(descriptor)}-{os.getpid()}-{self.staging_counter}-{uuid.uuid4().hex}"
        stage = self.staging_dir / token
        stage.mkdir(parents=False, exist_ok=False)
        binding = {
            "artifact_id": descriptor.artifact_id,
            "sha256": descriptor.sha256,
            "size_bytes": descriptor.size_bytes,
        }
        _atomic_write(stage / "binding.json", _canonical_json_bytes(binding),
                      hook=self.crash_hook, hook_prefix="staging_binding")
        (stage / "payload.partial").touch()
        return token

    def _stage_path(self, token: str) -> Path:
        stage = self.staging_dir / token
        if not stage.is_dir():
            raise ArtifactError(f"unknown artifact staging token {token!r}")
        return stage

    def append_staging(self, token: str, chunk: bytes) -> None:
        if not isinstance(chunk, bytes):
            raise ArtifactError("artifact staging chunks must be bytes")
        path = self._stage_path(token) / "payload.partial"
        with open(path, "ab") as fh:
            fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        if self.crash_hook is not None:
            self.crash_hook("staging:after_append_fsync")

    def staged_size(self, token: str) -> int:
        return (self._stage_path(token) / "payload.partial").stat().st_size

    def has_staging(self, token: str) -> bool:
        return (self.staging_dir / token).is_dir()

    def abort_staging(self, token: str) -> None:
        shutil.rmtree(self.staging_dir / token, ignore_errors=True)
        _fsync_directory(self.staging_dir)

    def commit_staging(self, token: str, descriptor: ArtifactDescriptor) -> None:
        stage = self._stage_path(token)
        try:
            binding = json.loads((stage / "binding.json").read_text("utf-8"))
        except Exception as exc:
            raise ArtifactIntegrityError("persistent staging binding is unreadable") from exc
        expected = {
            "artifact_id": descriptor.artifact_id,
            "sha256": descriptor.sha256,
            "size_bytes": descriptor.size_bytes,
        }
        if binding != expected:
            raise ArtifactIntegrityError("persistent staging is bound to a different descriptor")
        payload = (stage / "payload.partial").read_bytes()
        descriptor.verify(payload)

        final = self._committed_path(descriptor)
        temp = self.committed_dir / f".{final.name}.tmp.{uuid.uuid4().hex}"
        with open(temp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        if self.crash_hook is not None:
            self.crash_hook("commit:after_temp_fsync")
        os.replace(temp, final)
        _fsync_directory(self.committed_dir)
        self.durable_commits += 1
        if self.crash_hook is not None:
            self.crash_hook("commit:after_replace")
        self.abort_staging(token)

    def begin_resume(self, descriptor: ArtifactDescriptor, chunk_plan_digest: str) -> str:
        key, binding = self._resume_key_material(descriptor, chunk_plan_digest)
        directory = self.resume_dir / key
        directory.mkdir(parents=False, exist_ok=True)
        binding_path = directory / "binding.json"
        if binding_path.exists():
            try:
                current = json.loads(binding_path.read_text("utf-8"))
            except Exception as exc:
                raise ArtifactIntegrityError("resume checkpoint binding is unreadable") from exc
            if current != binding:
                raise ArtifactIntegrityError("resume checkpoint binding mismatch")
        else:
            _atomic_write(binding_path, _canonical_json_bytes(binding),
                          hook=self.crash_hook, hook_prefix="resume_binding")
        return key

    def append_resume_chunk(self, key: str, chunk: bytes) -> None:
        if not isinstance(chunk, bytes):
            raise ArtifactError("resume chunks must be immutable bytes")
        directory = self.resume_dir / key
        if not directory.is_dir() or not (directory / "binding.json").is_file():
            raise ArtifactError(f"unknown artifact resume checkpoint {key!r}")
        index = len(self._resume_chunk_paths(key))
        final = directory / f"chunk-{index:08d}.bin"
        _atomic_write(final, bytes(chunk), hook=self.crash_hook,
                      hook_prefix=f"resume_chunk:{index}")
        self.durable_resume_chunks += 1

    def _resume_chunk_paths(self, key: str) -> list[Path]:
        directory = self.resume_dir / key
        if not directory.is_dir():
            raise ArtifactError(f"unknown artifact resume checkpoint {key!r}")
        paths = sorted(directory.glob("chunk-*.bin"))
        expected = [directory / f"chunk-{i:08d}.bin" for i in range(len(paths))]
        if paths != expected:
            raise ArtifactIntegrityError("resume checkpoint chunk sequence has a gap")
        return paths

    def resume_chunks_snapshot(self, key: str) -> tuple[bytes, ...]:
        return tuple(path.read_bytes() for path in self._resume_chunk_paths(key))

    def resume_size(self, key: str) -> int:
        return sum(path.stat().st_size for path in self._resume_chunk_paths(key))


    def set_resume_transport_metadata(self, key: str, metadata: dict[str, str]) -> None:
        directory = self.resume_dir / key
        if not directory.is_dir() or not (directory / "binding.json").is_file():
            raise ArtifactError(f"unknown artifact resume checkpoint {key!r}")
        if not isinstance(metadata, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in metadata.items()):
            raise ArtifactError("resume transport metadata must be a string map")
        _atomic_write(directory / "transport.json", _canonical_json_bytes(metadata),
                      hook=self.crash_hook, hook_prefix="resume_transport")

    def resume_transport_metadata(self, key: str) -> dict[str, str] | None:
        path = self.resume_dir / key / "transport.json"
        if not path.is_file():
            return None
        try:
            value = json.loads(path.read_text("utf-8"))
        except Exception:
            # Transport validators are hints, not trust roots. A torn hint is
            # discarded while verified chunks remain subject to chunk hashes.
            path.unlink(missing_ok=True)
            _fsync_directory(path.parent)
            return None
        if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
            path.unlink(missing_ok=True)
            _fsync_directory(path.parent)
            return None
        return dict(value)

    def clear_resume(self, key: str) -> None:
        shutil.rmtree(self.resume_dir / key, ignore_errors=True)
        _fsync_directory(self.resume_dir)

    def resume_entries(self) -> int:
        return sum(1 for child in self.resume_dir.iterdir() if child.is_dir())

    # Test/research helpers: expose exact filesystem locations without granting
    # execution authority to them.
    def committed_path_for(self, descriptor: ArtifactDescriptor) -> Path:
        return self._committed_path(descriptor)

    def resume_path_for(self, descriptor: ArtifactDescriptor, chunk_plan_digest: str) -> Path:
        key, _ = self._resume_key_material(descriptor, chunk_plan_digest)
        return self.resume_dir / key
