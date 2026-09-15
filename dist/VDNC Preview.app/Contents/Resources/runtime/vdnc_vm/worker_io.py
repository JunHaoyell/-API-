from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class WorkerIOPolicyError(PermissionError):
    """Raised when the Experiment 042 Python audit policy denies worker I/O."""

    def __init__(self, message: str, *, operation: str) -> None:
        super().__init__(message)
        self.operation = operation


def _resolved(value: str | os.PathLike[str]) -> Path:
    return Path(value).expanduser().resolve(strict=False)


def _within(path: Path, roots: tuple[Path, ...]) -> bool:
    for root in roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def default_runtime_read_roots() -> tuple[Path, ...]:
    """Read-only roots needed for Python itself and installed trusted loaders.

    This is intentionally *not* an OS sandbox. It allows interpreter/library
    reads while blocking arbitrary paths outside those roots at the Python audit
    boundary. Native extensions/direct syscalls require a later OS sandbox layer.
    """
    roots: list[Path] = []
    prefixes = tuple({_resolved(sys.prefix), _resolved(sys.base_prefix)})
    candidates = [sys.prefix, sys.base_prefix, *sys.path]
    for value in candidates:
        if not value or not isinstance(value, str):
            continue
        try:
            path = _resolved(value)
        except Exception:
            continue
        # Do not whitelist the application/project working tree just because it
        # appears on sys.path. Trusted loader modules are imported before the
        # policy is installed; post-start reads are limited to interpreter /
        # installed-library roots plus explicit artifacts/control/scratch paths.
        if not any(_within(path, (prefix,)) or path == prefix for prefix in prefixes):
            continue
        if path.exists() and path not in roots:
            roots.append(path)
    return tuple(roots)


@dataclass(frozen=True)
class WorkerIOPolicy:
    artifact_read_paths: tuple[Path, ...]
    read_roots: tuple[Path, ...]
    write_roots: tuple[Path, ...]
    deny_network: bool = True
    deny_subprocess: bool = True

    @classmethod
    def build(
        cls,
        *,
        artifact_paths: Iterable[str | os.PathLike[str]],
        control_root: str | os.PathLike[str],
        scratch_root: str | os.PathLike[str],
        runtime_read_roots: Iterable[str | os.PathLike[str]] | None = None,
    ) -> "WorkerIOPolicy":
        roots = default_runtime_read_roots() if runtime_read_roots is None else tuple(
            _resolved(item) for item in runtime_read_roots
        )
        return cls(
            artifact_read_paths=tuple(_resolved(item) for item in artifact_paths),
            read_roots=tuple(roots) + (_resolved(control_root), _resolved(scratch_root)),
            write_roots=(_resolved(control_root), _resolved(scratch_root)),
        )

    def _path(self, value) -> Path | None:
        if isinstance(value, int):
            return None
        if isinstance(value, bytes):
            value = os.fsdecode(value)
        if not isinstance(value, (str, os.PathLike)):
            return None
        return _resolved(value)

    @staticmethod
    def _write_open(mode, flags) -> bool:
        if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
            return True
        if isinstance(flags, int):
            mask = 0
            for name in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"):
                mask |= int(getattr(os, name, 0))
            return bool(flags & mask)
        return False

    def _allow_read(self, path: Path) -> bool:
        return path in self.artifact_read_paths or _within(path, self.read_roots)

    def _allow_write(self, path: Path) -> bool:
        return _within(path, self.write_roots)

    def deny(self, operation: str, detail: str) -> None:
        raise WorkerIOPolicyError(
            f"worker I/O policy denied {operation}: {detail}", operation=operation
        )

    def audit(self, event: str, args: tuple[object, ...]) -> None:
        if self.deny_network and event.startswith("socket."):
            self.deny("network", event)
        if self.deny_subprocess and event in {
            "subprocess.Popen", "os.posix_spawn", "os.posix_spawnp", "os.system",
        }:
            self.deny("subprocess", event)

        if event == "open":
            path = self._path(args[0] if args else None)
            if path is None:
                # Existing numeric descriptors are not granted by this policy.
                self.deny("open_fd", repr(args[0] if args else None))
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else None
            if self._write_open(mode, flags):
                if not self._allow_write(path):
                    self.deny("file_write", str(path))
            elif not self._allow_read(path):
                self.deny("file_read", str(path))
            return

        mutation_events = {
            "os.remove", "os.unlink", "os.rmdir", "os.mkdir", "os.chmod",
            "os.chown", "os.truncate", "os.link", "os.symlink", "os.utime",
        }
        if event in mutation_events:
            path = self._path(args[0] if args else None)
            if path is None or not self._allow_write(path):
                self.deny("file_mutation", str(path))
            return

        if event in {"os.rename", "os.replace"}:
            src = self._path(args[0] if len(args) > 0 else None)
            dst = self._path(args[1] if len(args) > 1 else None)
            if src is None or dst is None or not self._allow_write(src) or not self._allow_write(dst):
                self.deny("file_rename", f"{src!s} -> {dst!s}")

    def install(self) -> None:
        sys.addaudithook(self.audit)
