from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ResourceProfileError(ValueError):
    """Raised when an implementation resource profile is malformed or incompatible."""

    def __init__(self, message: str, *, status: str = "resource_profile_invalid") -> None:
        super().__init__(message)
        self.status = status


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _normalize_arch(value: str) -> str:
    lowered = value.strip().lower()
    aliases = {
        "aarch64": "arm64",
        "arm64": "arm64",
        "amd64": "x86_64",
        "x86_64": "x86_64",
        "x64": "x86_64",
    }
    return aliases.get(lowered, lowered)


@dataclass(frozen=True)
class DeviceProfile:
    """Locally observed execution resources used by the resolver.

    This is local policy/input, not publisher metadata.  Tests may inject an exact
    profile; production callers may use :func:`detect_device_profile`.
    """

    ram_bytes: int
    free_disk_bytes: int
    cpu_threads: int
    architecture: str
    accelerators: tuple[str, ...] = ("cpu",)
    device_profile_version: str = "1"

    def __post_init__(self) -> None:
        if self.device_profile_version != "1":
            raise ResourceProfileError("unsupported device profile version")
        for field_name in ("ram_bytes", "free_disk_bytes", "cpu_threads"):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ResourceProfileError(f"device.{field_name} must be a non-negative integer")
        if self.cpu_threads < 1:
            raise ResourceProfileError("device.cpu_threads must be at least 1")
        if not isinstance(self.architecture, str) or not self.architecture.strip():
            raise ResourceProfileError("device.architecture must be a non-empty string")
        normalized_accelerators = tuple(sorted({str(item).strip().lower() for item in self.accelerators if str(item).strip()}))
        if not normalized_accelerators:
            raise ResourceProfileError("device.accelerators must contain at least one execution backend")
        object.__setattr__(self, "architecture", _normalize_arch(self.architecture))
        object.__setattr__(self, "accelerators", normalized_accelerators)

    def as_dict(self) -> dict[str, Any]:
        return {
            "device_profile_version": self.device_profile_version,
            "ram_bytes": self.ram_bytes,
            "free_disk_bytes": self.free_disk_bytes,
            "cpu_threads": self.cpu_threads,
            "architecture": self.architecture,
            "accelerators": list(self.accelerators),
        }


@dataclass(frozen=True)
class ResourceProfile:
    """Publisher-authorized minimum resources for one exact implementation.

    The profile is bound to the concrete Implementation Manifest digest.  It is
    separately signed in Experiment 039 so unsigned resource claims cannot affect
    resolver authority.
    """

    implementation_manifest_sha256: str
    release_epoch: int
    min_ram_bytes: int
    min_free_disk_bytes: int
    min_cpu_threads: int
    required_accelerators: tuple[str, ...] = ("cpu",)
    supported_architectures: tuple[str, ...] = ()
    resource_profile_version: str = "1"

    def __post_init__(self) -> None:
        if self.resource_profile_version != "1":
            raise ResourceProfileError("unsupported resource profile version")
        if not isinstance(self.implementation_manifest_sha256, str) or not self.implementation_manifest_sha256.startswith("sha256:") or len(self.implementation_manifest_sha256) != 71:
            raise ResourceProfileError("resource profile implementation digest is invalid")
        try:
            int(self.implementation_manifest_sha256[7:], 16)
        except ValueError as exc:
            raise ResourceProfileError("resource profile implementation digest is invalid") from exc
        if not isinstance(self.release_epoch, int) or isinstance(self.release_epoch, bool) or self.release_epoch < 0:
            raise ResourceProfileError("resource_profile.release_epoch must be a non-negative integer")
        for field_name in ("min_ram_bytes", "min_free_disk_bytes", "min_cpu_threads"):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ResourceProfileError(f"resource_profile.{field_name} must be a non-negative integer")
        if self.min_cpu_threads < 1:
            raise ResourceProfileError("resource_profile.min_cpu_threads must be at least 1")
        accelerators = tuple(sorted({str(item).strip().lower() for item in self.required_accelerators if str(item).strip()}))
        if not accelerators:
            raise ResourceProfileError("resource_profile.required_accelerators must not be empty")
        architectures = tuple(sorted({_normalize_arch(str(item)) for item in self.supported_architectures if str(item).strip()}))
        object.__setattr__(self, "required_accelerators", accelerators)
        object.__setattr__(self, "supported_architectures", architectures)

    @classmethod
    def from_dict(cls, data: Any) -> "ResourceProfile":
        if not isinstance(data, dict):
            raise ResourceProfileError("resource profile must be an object")
        allowed = {
            "resource_profile_version",
            "implementation_manifest_sha256",
            "release_epoch",
            "min_ram_bytes",
            "min_free_disk_bytes",
            "min_cpu_threads",
            "required_accelerators",
            "supported_architectures",
        }
        if set(data) != allowed:
            raise ResourceProfileError("resource profile field mismatch")
        if not isinstance(data.get("required_accelerators"), list) or not isinstance(data.get("supported_architectures"), list):
            raise ResourceProfileError("resource profile accelerator/architecture fields must be lists")
        return cls(
            implementation_manifest_sha256=data["implementation_manifest_sha256"],
            release_epoch=data["release_epoch"],
            min_ram_bytes=data["min_ram_bytes"],
            min_free_disk_bytes=data["min_free_disk_bytes"],
            min_cpu_threads=data["min_cpu_threads"],
            required_accelerators=tuple(data["required_accelerators"]),
            supported_architectures=tuple(data["supported_architectures"]),
            resource_profile_version=data["resource_profile_version"],
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "resource_profile_version": self.resource_profile_version,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
            "release_epoch": self.release_epoch,
            "min_ram_bytes": self.min_ram_bytes,
            "min_free_disk_bytes": self.min_free_disk_bytes,
            "min_cpu_threads": self.min_cpu_threads,
            "required_accelerators": list(self.required_accelerators),
            "supported_architectures": list(self.supported_architectures),
        }

    @property
    def digest(self) -> str:
        return "sha256:" + hashlib.sha256(_canonical(self.as_dict())).hexdigest()

    @property
    def resource_cost(self) -> tuple[int, int, int, int]:
        return (
            self.min_ram_bytes,
            self.min_free_disk_bytes,
            self.min_cpu_threads,
            len(self.required_accelerators),
        )

    def assert_implementation_binding(self, implementation_digest: str) -> None:
        if self.implementation_manifest_sha256 != implementation_digest:
            raise ResourceProfileError(
                "resource profile is bound to a different implementation manifest",
                status="resource_profile_binding_mismatch",
            )

    def compatibility_status(self, device: DeviceProfile) -> str | None:
        if device.ram_bytes < self.min_ram_bytes:
            return "device_ram_insufficient"
        if device.free_disk_bytes < self.min_free_disk_bytes:
            return "device_disk_insufficient"
        if device.cpu_threads < self.min_cpu_threads:
            return "device_cpu_insufficient"
        if self.supported_architectures and device.architecture not in self.supported_architectures:
            return "device_architecture_unsupported"
        if not set(self.required_accelerators).issubset(set(device.accelerators)):
            return "device_accelerator_unavailable"
        return None


def detect_device_profile(path: str | os.PathLike[str] | None = None) -> DeviceProfile:
    """Best-effort local resource observation using stdlib plus optional torch.

    No remote service is consulted.  CPU is always available; CUDA/MPS are added
    only when a local torch build reports them available.
    """

    cpu_threads = max(1, os.cpu_count() or 1)
    ram_bytes = 0
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        ram_bytes = int(page_size) * int(pages)
    except (AttributeError, OSError, ValueError):
        pass
    try:
        free_disk = shutil.disk_usage(Path(path or ".").resolve()).free
    except OSError:
        free_disk = 0
    accelerators = {"cpu"}
    try:  # optional and deliberately local-only
        import torch  # type: ignore
        if bool(torch.cuda.is_available()):
            accelerators.add("cuda")
        mps = getattr(getattr(torch, "backends", None), "mps", None)
        if mps is not None and bool(mps.is_available()):
            accelerators.add("mps")
    except Exception:
        pass
    return DeviceProfile(
        ram_bytes=max(0, ram_bytes),
        free_disk_bytes=max(0, int(free_disk)),
        cpu_threads=cpu_threads,
        architecture=_normalize_arch(platform.machine() or "unknown"),
        accelerators=tuple(sorted(accelerators)),
    )
