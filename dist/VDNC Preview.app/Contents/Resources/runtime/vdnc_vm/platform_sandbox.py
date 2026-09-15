from __future__ import annotations

import ctypes
import ctypes.util
import errno
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class PlatformSandboxError(RuntimeError):
    def __init__(self, message: str, *, status: str = "platform_sandbox_unavailable") -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class PlatformSandboxInfo:
    backend: str
    available: bool
    kernel_enforced: bool
    detail: str


def _probe_unshare() -> bool:
    command = shutil.which("unshare")
    if not command:
        return False
    try:
        completed = subprocess.run(
            [command, "--user", "--map-root-user", "--mount", "--net", "true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
    except Exception:
        return False
    return completed.returncode == 0


def detect_platform_sandbox() -> PlatformSandboxInfo:
    system = platform.system()
    if system == "Linux":
        if _probe_unshare():
            return PlatformSandboxInfo(
                backend="linux-user-mount-netns-chroot",
                available=True,
                kernel_enforced=True,
                detail="unprivileged user/mount/network namespaces with chroot and no_new_privs",
            )
        return PlatformSandboxInfo(
            backend="linux-user-mount-netns-chroot",
            available=False,
            kernel_enforced=True,
            detail="required unshare user/mount/network namespaces are unavailable",
        )
    if system == "Darwin":
        # Experiment 043 uses the in-place Seatbelt API only as a reproducible
        # research backend. Production macOS packaging should use App Sandbox
        # entitlements on a dedicated helper executable. Modern macOS may keep
        # system dylibs in the dyld shared cache, so Path.exists() is not a
        # reliable availability test; actually dlopen candidates and require
        # the sandbox_init symbol.
        candidates = [
            ctypes.util.find_library("sandbox"),
            "/usr/lib/libsandbox.dylib",
            ctypes.util.find_library("System"),
            "/usr/lib/libSystem.B.dylib",
        ]
        errors: list[str] = []
        for candidate in candidates:
            if not candidate:
                continue
            try:
                library = ctypes.CDLL(candidate)
                if hasattr(library, "sandbox_init"):
                    return PlatformSandboxInfo(
                        backend="darwin-seatbelt-experimental",
                        available=True,
                        kernel_enforced=True,
                        detail=(
                            "Seatbelt sandbox_init research backend available via dyld; "
                            "production target is a signed App Sandbox helper"
                        ),
                    )
                errors.append(f"{candidate}: sandbox_init symbol missing")
            except Exception as exc:  # pragma: no cover - Darwin only
                errors.append(f"{candidate}: {exc}")
        return PlatformSandboxInfo(
            backend="darwin-seatbelt-experimental",
            available=False,
            kernel_enforced=True,
            detail="Seatbelt sandbox_init unavailable: " + ("; ".join(errors) or "no dylib candidate"),
        )
    if system == "Windows":
        return PlatformSandboxInfo(
            backend="windows-appcontainer-planned",
            available=False,
            kernel_enforced=True,
            detail="AppContainer/Job Object adapter is not implemented in this prototype",
        )
    return PlatformSandboxInfo(
        backend="unsupported",
        available=False,
        kernel_enforced=False,
        detail=f"no native sandbox backend for {system}",
    )


def wrap_worker_command(command: list[str], *, enabled: bool) -> tuple[list[str], str]:
    if not enabled:
        return command, "none"
    info = detect_platform_sandbox()
    if not info.available:
        raise PlatformSandboxError(info.detail)
    if platform.system() == "Linux":
        unshare = shutil.which("unshare")
        if not unshare:
            raise PlatformSandboxError("unshare command disappeared after sandbox probe")
        # Without --fork, unshare execs the Python worker in place, keeping the
        # Popen PID identical to the supervised worker PID.
        return [unshare, "--user", "--map-root-user", "--mount", "--net", *command], info.backend
    return command, info.backend


# Linux mount constants.
_MS_RDONLY = 1
_MS_NOSUID = 2
_MS_NODEV = 4
_MS_NOEXEC = 8
_MS_REMOUNT = 32
_MS_BIND = 4096
_MS_REC = 16384
_MS_PRIVATE = 1 << 18
_PR_SET_NO_NEW_PRIVS = 38


def _linux_mount(source: str | None, target: str, flags: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    mount = libc.mount
    mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_void_p]
    mount.restype = ctypes.c_int
    src = None if source is None else os.fsencode(source)
    if mount(src, os.fsencode(target), None, flags, None) != 0:
        err = ctypes.get_errno()
        raise PlatformSandboxError(
            f"linux sandbox mount failed for {target}: {os.strerror(err)}",
            status="platform_sandbox_setup_failed",
        )


def _linux_bind(source: Path, sandbox_root: Path, *, read_only: bool) -> None:
    source = source.resolve(strict=True)
    target = sandbox_root / str(source).lstrip("/")
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch(exist_ok=True)
    _linux_mount(str(source), str(target), _MS_BIND)
    remount = _MS_BIND | _MS_REMOUNT | _MS_NOSUID | _MS_NODEV
    if read_only:
        remount |= _MS_RDONLY
    if source.is_dir() and not read_only:
        # Scratch/control data are never executable.
        remount |= _MS_NOEXEC
    _linux_mount(None, str(target), remount)


def _apply_linux_namespace_chroot(
    *, artifact_paths: Iterable[str], control_root: str, scratch_root: str
) -> str:
    # The parent launches this process inside a fresh user+mount+network
    # namespace. Make mount propagation private before creating bind views.
    _linux_mount(None, "/", _MS_REC | _MS_PRIVATE)
    control = Path(control_root).resolve(strict=True)
    scratch = Path(scratch_root).resolve(strict=True)
    sandbox_root = control.parent / "native-root"
    sandbox_root.mkdir(parents=True, exist_ok=True)
    # Make the synthetic root its own mount so it can be remounted read-only
    # after the explicit bind views are installed.  Writable control/scratch
    # remain separate child mounts.
    _linux_mount(str(sandbox_root), str(sandbox_root), _MS_BIND)

    # Only explicit worker control/scratch and exact verified artifact files are
    # visible after chroot.  The project tree and the user's home never enter it.
    _linux_bind(control, sandbox_root, read_only=False)
    if scratch != control and not str(scratch).startswith(str(control) + os.sep):
        _linux_bind(scratch, sandbox_root, read_only=False)
    for item in artifact_paths:
        _linux_bind(Path(item), sandbox_root, read_only=True)
    # Deny arbitrary writes into the synthetic root itself.  Explicit scratch
    # and control bind mounts remain writable child mounts.
    _linux_mount(None, str(sandbox_root), _MS_BIND | _MS_REMOUNT | _MS_RDONLY | _MS_NOSUID | _MS_NODEV | _MS_NOEXEC)

    os.chroot(sandbox_root)
    os.chdir("/")
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    prctl.restype = ctypes.c_int
    if prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        err = ctypes.get_errno()
        raise PlatformSandboxError(
            f"PR_SET_NO_NEW_PRIVS failed: {os.strerror(err)}",
            status="platform_sandbox_setup_failed",
        )
    return "linux-user-mount-netns-chroot"


def _sbpl_quote(path: str) -> str:
    return path.replace("\\", "\\\\").replace('"', '\\"')


def _apply_darwin_seatbelt(
    *, artifact_paths: Iterable[str], control_root: str, scratch_root: str,
    runtime_read_roots: Iterable[str],
) -> str:
    library = None
    last_error: Exception | None = None
    candidates = [
        ctypes.util.find_library("sandbox"),
        "/usr/lib/libsandbox.dylib",
        ctypes.util.find_library("System"),
        "/usr/lib/libSystem.B.dylib",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            library = ctypes.CDLL(candidate)
            if hasattr(library, "sandbox_init"):
                break
            library = None
        except Exception as exc:  # pragma: no cover - Darwin only
            last_error = exc
            library = None
    if library is None or not hasattr(library, "sandbox_init"):
        raise PlatformSandboxError(
            f"Seatbelt sandbox_init unavailable: {last_error or 'symbol not found'}"
        )

    read_paths = [Path(p).resolve(strict=True) for p in artifact_paths]
    runtime_roots = [Path(p).resolve(strict=False) for p in runtime_read_roots if Path(p).exists()]
    control = Path(control_root).resolve(strict=True)
    scratch = Path(scratch_root).resolve(strict=True)
    profile = [
        "(version 1)",
        "(deny default)",
        '(import "bsd.sb")',
        "(allow sysctl-read)",
        "(allow signal (target self))",
        "(allow process-info* (target self))",
    ]
    for root in runtime_roots:
        q = _sbpl_quote(str(root))
        profile.append(f'(allow file-read* file-read-metadata (subpath "{q}"))')
        profile.append(f'(allow file-map-executable (subpath "{q}"))')
    for path in read_paths:
        q = _sbpl_quote(str(path))
        profile.append(f'(allow file-read* file-read-metadata (literal "{q}"))')
    for root in (control, scratch):
        q = _sbpl_quote(str(root))
        profile.append(f'(allow file-read* file-read-metadata file-write* (subpath "{q}"))')
    # No network* and no process-exec grants are emitted.
    source = "\n".join(profile).encode("utf-8")
    sandbox_init = library.sandbox_init
    sandbox_init.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p)]
    sandbox_init.restype = ctypes.c_int
    error_buf = ctypes.c_char_p()
    result = sandbox_init(source, 0, ctypes.byref(error_buf))
    if result != 0:
        message = error_buf.value.decode("utf-8", "replace") if error_buf.value else "unknown Seatbelt error"
        free_error = getattr(library, "sandbox_free_error", None)
        if free_error is not None and error_buf.value:
            try:
                free_error(error_buf)
            except Exception:
                pass
        raise PlatformSandboxError(
            f"Seatbelt sandbox_init failed: {message}",
            status="platform_sandbox_setup_failed",
        )
    return "darwin-seatbelt-experimental"


def apply_platform_sandbox(
    *, artifact_paths: Iterable[str], control_root: str, scratch_root: str,
    runtime_read_roots: Iterable[str] = (), enabled: bool,
) -> str:
    if not enabled:
        return "none"
    system = platform.system()
    if system == "Linux":
        return _apply_linux_namespace_chroot(
            artifact_paths=artifact_paths, control_root=control_root, scratch_root=scratch_root
        )
    if system == "Darwin":
        return _apply_darwin_seatbelt(
            artifact_paths=artifact_paths,
            control_root=control_root,
            scratch_root=scratch_root,
            runtime_read_roots=runtime_read_roots,
        )
    raise PlatformSandboxError(f"native sandbox backend unavailable on {system}")
