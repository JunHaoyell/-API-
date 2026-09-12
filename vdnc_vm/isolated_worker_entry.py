from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import mmap  # preloaded before native sandbox activation
import socket  # preloaded before native sandbox activation
import subprocess  # preloaded before native sandbox activation
import ctypes  # preloaded before native sandbox activation
from pathlib import Path
from types import SimpleNamespace

from .artifacts import (
    ArtifactDescriptor,
    ArtifactFileSnapshot,
    ArtifactIntegrityError,
    ArtifactLoaderError,
    ArtifactSnapshot,
    build_default_artifact_loader_registry,
    preload_artifact_loader_runtime,
)
from .worker_io import WorkerIOPolicy, WorkerIOPolicyError, default_runtime_read_roots
from .platform_sandbox import PlatformSandboxError, apply_platform_sandbox


def atomic_json(path: Path, value) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def verify_file_row(row: dict, descriptor: ArtifactDescriptor) -> tuple[ArtifactFileSnapshot, int]:
    path = Path(row["path"]).resolve(strict=True)
    stat = path.stat()
    if int(stat.st_dev) != int(row["device"]) or int(stat.st_ino) != int(row["inode"]):
        raise ArtifactIntegrityError("artifact file identity changed during worker handoff")
    if int(stat.st_size) != int(row["size_bytes"]) or int(stat.st_size) != descriptor.size_bytes:
        raise ArtifactIntegrityError("artifact file size changed during worker handoff")

    verification_mode = str(row.get("verification_mode", "full_hash"))
    rehash_bytes = 0
    if verification_mode == "attested":
        # Experiment 043: the trusted host already authenticated the cache
        # attestation. The child must still bind that claim to the exact file
        # object and freshness tuple before using it; any metadata drift forces
        # parent-side re-attestation on the next attempt.
        if type(row.get("mtime_ns")) is not int or type(row.get("ctime_ns")) is not int:
            raise ArtifactIntegrityError("attested worker handoff is missing file timestamps")
        if int(stat.st_mtime_ns) != int(row["mtime_ns"]) or int(stat.st_ctime_ns) != int(row["ctime_ns"]):
            raise ArtifactIntegrityError("attested artifact metadata changed during worker handoff")
        attestation_digest = row.get("attestation_digest")
        if not isinstance(attestation_digest, str) or not attestation_digest.startswith("sha256:"):
            raise ArtifactIntegrityError("attested worker handoff is missing attestation digest")
    else:
        digest = hashlib.sha256()
        with open(path, "rb", buffering=0) as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                rehash_bytes += len(chunk)
                digest.update(chunk)
        actual = "sha256:" + digest.hexdigest()
        if actual != descriptor.sha256:
            raise ArtifactIntegrityError(
                f"artifact file digest mismatch: expected {descriptor.sha256}, got {actual}"
            )
        attestation_digest = None
    return ArtifactFileSnapshot(
        descriptor=descriptor,
        path=str(path),
        device=int(stat.st_dev),
        inode=int(stat.st_ino),
        size_bytes=int(stat.st_size),
        verification_mode=verification_mode,
        mtime_ns=int(stat.st_mtime_ns),
        ctime_ns=int(stat.st_ctime_ns),
        attestation_digest=attestation_digest,
    ), rehash_bytes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--ready", required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args()
    request_path, ready_path, start_path, result_path = map(Path, (args.request, args.ready, args.start, args.result))
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        if request.get("protocol_version") not in {"1", "2", "3"}:
            raise ValueError("unsupported worker protocol")
        snapshots = []
        artifact_paths: list[str] = []
        artifact_rehash_bytes = 0
        for row in request["artifacts"]:
            descriptor = ArtifactDescriptor.from_dict(row["descriptor"])
            if row.get("transfer") == "file":
                snapshot, rehash_bytes = verify_file_row(row, descriptor)
                artifact_rehash_bytes += rehash_bytes
                snapshots.append(snapshot)
                artifact_paths.append(snapshot.path)
            else:
                payload = (request_path.parent / row["filename"]).read_bytes()
                descriptor.verify(payload)
                snapshots.append(ArtifactSnapshot(descriptor, payload))
        registry = build_default_artifact_loader_registry()
        loader_id = request["loader_id"]
        loader = registry.loaders.get(loader_id)
        if loader is None:
            raise ArtifactLoaderError(f"artifact loader {loader_id!r} is not installed in isolated worker")
        # Native runtimes may need shared libraries mapped before the OS sandbox
        # closes the filesystem/network view. This does not load or execute model bytes.
        preload_artifact_loader_runtime(loader_id)
        step = SimpleNamespace(**request["step"])
        scratch = request_path.parent / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        runtime_read_roots = tuple(str(path) for path in default_runtime_read_roots())
        io_policy = None
        if request.get("io_confinement"):
            io_policy = WorkerIOPolicy.build(
                artifact_paths=artifact_paths,
                control_root=str(request.get("control_root") or request_path.parent),
                scratch_root=scratch,
                runtime_read_roots=runtime_read_roots,
            )
        atomic_json(ready_path, {"protocol_version": request["protocol_version"], "status": "ready", "pid": os.getpid()})
        deadline = time.monotonic() + 10.0
        while not start_path.exists():
            if time.monotonic() > deadline:
                raise RuntimeError("worker start gate timeout")
            time.sleep(0.001)

        context = dict(request["context"])
        context["worker_scratch_dir"] = str(scratch)
        sandbox_backend = "none"
        if request.get("native_sandbox"):
            sandbox_backend = apply_platform_sandbox(
                artifact_paths=artifact_paths,
                control_root=str(request.get("control_root") or result_path.parent),
                scratch_root=str(scratch),
                runtime_read_roots=runtime_read_roots,
                enabled=True,
            )
        if io_policy is not None:
            io_policy.install()

        output = loader(tuple(snapshots), step, context, list(request["feedback"]))
        atomic_json(result_path, {
            "protocol_version": request["protocol_version"],
            "event": "result",
            "output": output,
            "artifact_rehash_bytes": artifact_rehash_bytes,
            "platform_sandbox_backend": sandbox_backend,
            "native_inference_calls": int(getattr(loader, "inference_calls", 0) or 0),
            "native_output": [float(v) for v in (getattr(loader, "last_output", ()) or ())],
            "runtime_family": str(getattr(loader, "runtime_family", "") or ""),
        })
    except ArtifactIntegrityError as exc:
        atomic_json(result_path, {
            "protocol_version": "2",
            "event": "artifact_identity_failed",
            "message": str(exc),
        })
        raise SystemExit(73)
    except PlatformSandboxError as exc:
        atomic_json(result_path, {
            "protocol_version": request.get("protocol_version", "3") if 'request' in locals() else "3",
            "event": "platform_sandbox_error",
            "status": exc.status,
            "message": str(exc),
        })
        raise SystemExit(74)
    except WorkerIOPolicyError as exc:
        atomic_json(result_path, {
            "protocol_version": "2",
            "event": "io_denied",
            "operation": exc.operation,
            "message": str(exc),
        })
        raise SystemExit(72)
    except ArtifactLoaderError as exc:
        message = str(exc)
        event = "os_sandbox_denied" if message.startswith("native_sandbox_denied:") else "loader_error"
        atomic_json(result_path, {"protocol_version": request.get("protocol_version", "1") if 'request' in locals() else "1", "event": event, "message": message})
        raise SystemExit(75 if event == "os_sandbox_denied" else 70)
    except BaseException as exc:
        try:
            atomic_json(result_path, {"protocol_version": request.get("protocol_version", "1") if 'request' in locals() else "1", "event": "worker_error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            raise SystemExit(71)


if __name__ == "__main__":
    main()
