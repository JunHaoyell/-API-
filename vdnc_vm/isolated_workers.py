from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .artifacts import ArtifactFileSnapshot, ArtifactSnapshot
from .runtime_budgets import RuntimeBudgetProfile
from .platform_sandbox import PlatformSandboxError, wrap_worker_command


class IsolatedWorkerError(RuntimeError):
    def __init__(self, message: str, *, status: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class IsolatedWorkerResult:
    output: Any
    wall_millis: float
    cpu_millis: float
    peak_rss_delta_bytes: int
    exit_code: int
    artifact_rehash_bytes: int = 0
    platform_sandbox_backend: str = "none"
    native_inference_calls: int = 0
    native_output: tuple[float, ...] = ()
    runtime_family: str = ""


@dataclass
class IsolatedWorkerExecutor:
    """Fresh-subprocess loader execution with JSON-only return protocol.

    Verified snapshots are materialized into a private temporary workspace. The
    child reconstructs and re-verifies each descriptor, announces readiness, then
    waits for a parent start gate. This lets the parent sample a clean child RSS/CPU
    baseline before model code runs. The parent kills the worker on signed runtime
    budget violations. Child output is JSON, never pickle.
    """

    sample_interval_seconds: float = 0.002
    startup_timeout_seconds: float = 10.0
    starts: int = 0
    completed: int = 0
    killed_for_memory: int = 0
    killed_for_timeout: int = 0
    killed_for_cpu: int = 0
    crashes: int = 0
    copied_artifact_bytes: int = 0
    file_handoffs: int = 0
    confined_starts: int = 0
    native_sandbox_starts: int = 0
    worker_artifact_rehash_bytes: int = 0

    @staticmethod
    def _psutil():
        try:
            import psutil  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise IsolatedWorkerError(
                "isolated worker containment requires the optional 'psutil' package",
                status="isolated_worker_unavailable",
            ) from exc
        return psutil

    @staticmethod
    def _atomic_json(path: Path, value: Any) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)

    def execute(
        self,
        loader_id: str,
        snapshots: tuple[ArtifactSnapshot, ...],
        step: Any,
        context: dict[str, Any],
        feedback: list[str],
        budget: RuntimeBudgetProfile,
        *,
        confine_io: bool = False,
        native_sandbox: bool = False,
    ) -> IsolatedWorkerResult:
        psutil = self._psutil()
        with tempfile.TemporaryDirectory(prefix="vdnc-worker-") as tmp_dir:
            root = Path(tmp_dir)
            request_path = root / "request.json"
            ready_path = root / "ready.json"
            start_path = root / "start"
            control_dir = root / "control"
            control_dir.mkdir(parents=True, exist_ok=True)
            result_path = control_dir / "result.json"
            artifact_rows = []
            for index, snapshot in enumerate(snapshots):
                if isinstance(snapshot, ArtifactFileSnapshot):
                    row = {
                        "descriptor": snapshot.descriptor.as_dict(),
                        "transfer": "file",
                        "path": snapshot.path,
                        "device": snapshot.device,
                        "inode": snapshot.inode,
                        "size_bytes": snapshot.size_bytes,
                        "verification_mode": snapshot.verification_mode,
                    }
                    if snapshot.verification_mode == "attested":
                        row.update({
                            "mtime_ns": snapshot.mtime_ns,
                            "ctime_ns": snapshot.ctime_ns,
                            "attestation_digest": snapshot.attestation_digest,
                        })
                    artifact_rows.append(row)
                    self.file_handoffs += 1
                else:
                    filename = f"artifact-{index}.bin"
                    (root / filename).write_bytes(snapshot.payload)
                    self.copied_artifact_bytes += len(snapshot.payload)
                    artifact_rows.append({
                        "descriptor": snapshot.descriptor.as_dict(),
                        "transfer": "copy",
                        "filename": filename,
                    })
            request = {
                "protocol_version": "3" if native_sandbox else ("2" if confine_io or any(row.get("transfer") == "file" for row in artifact_rows) else "1"),
                "io_confinement": bool(confine_io),
                "native_sandbox": bool(native_sandbox),
                "control_root": str(control_dir),
                "loader_id": loader_id,
                "artifacts": artifact_rows,
                "step": {
                    "id": str(getattr(step, "id", "worker-step")),
                    "capability": str(getattr(step, "capability", "")),
                    "instruction": str(getattr(step, "instruction", "")),
                    "input": getattr(step, "input", {}),
                },
                "context": context,
                "feedback": feedback,
            }
            try:
                self._atomic_json(request_path, request)
            except (TypeError, ValueError) as exc:
                raise IsolatedWorkerError(
                    f"isolated worker request is not JSON-serializable: {exc}",
                    status="isolated_worker_protocol_error",
                ) from exc

            base_command = [
                sys.executable,
                "-m",
                "vdnc_vm.isolated_worker_entry",
                "--request", str(request_path),
                "--ready", str(ready_path),
                "--start", str(start_path),
                "--result", str(result_path),
            ]
            try:
                worker_command, sandbox_backend = wrap_worker_command(
                    base_command, enabled=native_sandbox
                )
            except PlatformSandboxError as exc:
                raise IsolatedWorkerError(str(exc), status=exc.status) from exc
            proc = subprocess.Popen(
                worker_command,
                cwd=str(Path(__file__).resolve().parents[1]),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.starts += 1
            if confine_io:
                self.confined_starts += 1
            if native_sandbox:
                self.native_sandbox_starts += 1
            psproc = psutil.Process(proc.pid)
            startup_deadline = time.monotonic() + self.startup_timeout_seconds
            while not ready_path.exists():
                if proc.poll() is not None:
                    if result_path.exists():
                        try:
                            early = json.loads(result_path.read_text(encoding="utf-8"))
                        except Exception:
                            early = {}
                        if early.get("event") == "artifact_identity_failed":
                            raise IsolatedWorkerError(
                                str(early.get("message", "isolated worker artifact identity changed")),
                                status="isolated_worker_artifact_identity_failed",
                            )
                        if early.get("event") == "io_denied":
                            raise IsolatedWorkerError(
                                str(early.get("message", "isolated worker I/O denied")),
                                status="isolated_worker_io_denied",
                            )
                        if early.get("event") == "platform_sandbox_error":
                            raise IsolatedWorkerError(
                                str(early.get("message", "platform sandbox setup failed")),
                                status=str(early.get("status", "platform_sandbox_setup_failed")),
                            )
                        if early.get("event") == "loader_error":
                            raise IsolatedWorkerError(
                                str(early.get("message", "isolated loader preload error")),
                                status="artifact_loader_error",
                            )
                    self.crashes += 1
                    raise IsolatedWorkerError(
                        f"isolated worker exited before readiness with code {proc.returncode}",
                        status="isolated_worker_crashed",
                    )
                if time.monotonic() > startup_deadline:
                    proc.kill(); proc.wait()
                    self.crashes += 1
                    raise IsolatedWorkerError(
                        "isolated worker did not become ready",
                        status="isolated_worker_unavailable",
                    )
                time.sleep(self.sample_interval_seconds)
            try:
                ready = json.loads(ready_path.read_text(encoding="utf-8"))
            except Exception as exc:
                proc.kill(); proc.wait()
                raise IsolatedWorkerError(
                    f"isolated worker ready protocol invalid: {exc}",
                    status="isolated_worker_protocol_error",
                ) from exc
            if ready.get("protocol_version") != request["protocol_version"] or ready.get("status") != "ready":
                proc.kill(); proc.wait()
                raise IsolatedWorkerError(
                    "isolated worker ready protocol mismatch",
                    status="isolated_worker_protocol_error",
                )
            try:
                baseline_rss = int(psproc.memory_info().rss)
                cpu0 = psproc.cpu_times()
                baseline_cpu = (float(cpu0.user) + float(cpu0.system)) * 1000.0
            except psutil.NoSuchProcess as exc:
                self.crashes += 1
                raise IsolatedWorkerError(
                    "isolated worker disappeared before execution",
                    status="isolated_worker_crashed",
                ) from exc
            peak_rss = baseline_rss
            start_path.write_text("go\n", encoding="utf-8")
            wall_start = time.perf_counter()
            last_cpu_delta = 0.0

            def hard_kill(status: str) -> None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                proc.wait()
                if status == "isolated_worker_memory_exceeded":
                    self.killed_for_memory += 1
                elif status == "isolated_worker_timeout":
                    self.killed_for_timeout += 1
                elif status == "isolated_worker_cpu_exceeded":
                    self.killed_for_cpu += 1
                raise IsolatedWorkerError(status.replace("_", " "), status=status)

            while proc.poll() is None:
                wall_ms = (time.perf_counter() - wall_start) * 1000.0
                if wall_ms > budget.max_wall_millis:
                    hard_kill("isolated_worker_timeout")
                try:
                    rss = int(psproc.memory_info().rss)
                    peak_rss = max(peak_rss, rss)
                    if max(0, peak_rss - baseline_rss) > budget.max_peak_rss_delta_bytes:
                        hard_kill("isolated_worker_memory_exceeded")
                    cpu = psproc.cpu_times()
                    last_cpu_delta = max(0.0, (float(cpu.user) + float(cpu.system)) * 1000.0 - baseline_cpu)
                    if last_cpu_delta > budget.max_cpu_millis:
                        hard_kill("isolated_worker_cpu_exceeded")
                except psutil.NoSuchProcess:
                    break
                time.sleep(self.sample_interval_seconds)
            exit_code = int(proc.wait())
            wall_ms = (time.perf_counter() - wall_start) * 1000.0
            peak_delta = max(0, peak_rss - baseline_rss)
            if not result_path.exists():
                self.crashes += 1
                raise IsolatedWorkerError(
                    f"isolated worker exited unexpectedly with code {exit_code}",
                    status="isolated_worker_crashed",
                )
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise IsolatedWorkerError(
                    f"isolated worker result protocol invalid: {exc}",
                    status="isolated_worker_protocol_error",
                ) from exc
            event = result.get("event")
            if exit_code == 0 and event == "result":
                self.completed += 1
                rehash_bytes = int(result.get("artifact_rehash_bytes", 0) or 0)
                self.worker_artifact_rehash_bytes += rehash_bytes
                return IsolatedWorkerResult(
                    result.get("output"), wall_ms, last_cpu_delta, peak_delta, exit_code,
                    artifact_rehash_bytes=rehash_bytes,
                    platform_sandbox_backend=str(result.get("platform_sandbox_backend", sandbox_backend)),
                    native_inference_calls=int(result.get("native_inference_calls", 0) or 0),
                    native_output=tuple(float(v) for v in (result.get("native_output", []) or [])),
                    runtime_family=str(result.get("runtime_family", "") or ""),
                )
            if event == "loader_error":
                raise IsolatedWorkerError(str(result.get("message", "isolated loader error")), status="artifact_loader_error")
            if event == "io_denied":
                raise IsolatedWorkerError(
                    str(result.get("message", "isolated worker I/O denied")),
                    status="isolated_worker_io_denied",
                )
            if event == "artifact_identity_failed":
                raise IsolatedWorkerError(
                    str(result.get("message", "isolated worker artifact identity changed")),
                    status="isolated_worker_artifact_identity_failed",
                )
            if event == "platform_sandbox_error":
                raise IsolatedWorkerError(
                    str(result.get("message", "platform sandbox setup failed")),
                    status=str(result.get("status", "platform_sandbox_setup_failed")),
                )
            if event == "os_sandbox_denied":
                raise IsolatedWorkerError(
                    str(result.get("message", "native OS sandbox denied operation")),
                    status="isolated_worker_os_sandbox_denied",
                )
            self.crashes += 1
            raise IsolatedWorkerError(str(result.get("message", f"worker exit {exit_code}")), status="isolated_worker_crashed")
