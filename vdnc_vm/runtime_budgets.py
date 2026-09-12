from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, TypeVar


class RuntimeBudgetError(ValueError):
    """Raised when a runtime budget profile or measurement is invalid."""

    def __init__(self, message: str, *, status: str = "runtime_budget_profile_invalid") -> None:
        super().__init__(message)
        self.status = status


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class RuntimeBudgetProfile:
    """Publisher-authorized *maximum* process-local execution envelope.

    Experiment 039 authenticated minimum resources used for device admission.  This
    profile is the complementary upper bound checked against locally observed
    execution.  It is bound to one exact Implementation Manifest and release epoch,
    and is separately signed by the authorizing publisher.

    The memory field is an RSS *delta from the invocation baseline*, not a total
    machine-memory limit.  Experiment 040 deliberately treats this as measured grant
    evidence rather than an OS sandbox/hard kill boundary.
    """

    implementation_manifest_sha256: str
    release_epoch: int
    max_peak_rss_delta_bytes: int
    max_wall_millis: int
    max_cpu_millis: int
    runtime_budget_version: str = "1"

    def __post_init__(self) -> None:
        if self.runtime_budget_version != "1":
            raise RuntimeBudgetError("unsupported runtime budget version")
        digest = self.implementation_manifest_sha256
        if not isinstance(digest, str) or not digest.startswith("sha256:") or len(digest) != 71:
            raise RuntimeBudgetError("runtime budget implementation digest is invalid")
        try:
            int(digest[7:], 16)
        except ValueError as exc:
            raise RuntimeBudgetError("runtime budget implementation digest is invalid") from exc
        if not isinstance(self.release_epoch, int) or isinstance(self.release_epoch, bool) or self.release_epoch < 0:
            raise RuntimeBudgetError("runtime_budget.release_epoch must be a non-negative integer")
        for field_name in ("max_peak_rss_delta_bytes", "max_wall_millis", "max_cpu_millis"):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise RuntimeBudgetError(f"runtime_budget.{field_name} must be a positive integer")

    @classmethod
    def from_dict(cls, data: Any) -> "RuntimeBudgetProfile":
        if not isinstance(data, dict):
            raise RuntimeBudgetError("runtime budget profile must be an object")
        allowed = {
            "runtime_budget_version",
            "implementation_manifest_sha256",
            "release_epoch",
            "max_peak_rss_delta_bytes",
            "max_wall_millis",
            "max_cpu_millis",
        }
        if set(data) != allowed:
            raise RuntimeBudgetError("runtime budget profile field mismatch")
        return cls(
            implementation_manifest_sha256=data["implementation_manifest_sha256"],
            release_epoch=data["release_epoch"],
            max_peak_rss_delta_bytes=data["max_peak_rss_delta_bytes"],
            max_wall_millis=data["max_wall_millis"],
            max_cpu_millis=data["max_cpu_millis"],
            runtime_budget_version=data["runtime_budget_version"],
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "runtime_budget_version": self.runtime_budget_version,
            "implementation_manifest_sha256": self.implementation_manifest_sha256,
            "release_epoch": self.release_epoch,
            "max_peak_rss_delta_bytes": self.max_peak_rss_delta_bytes,
            "max_wall_millis": self.max_wall_millis,
            "max_cpu_millis": self.max_cpu_millis,
        }

    @property
    def digest(self) -> str:
        return "sha256:" + hashlib.sha256(_canonical(self.as_dict())).hexdigest()

    def assert_implementation_binding(self, implementation_digest: str) -> None:
        if self.implementation_manifest_sha256 != implementation_digest:
            raise RuntimeBudgetError(
                "runtime budget profile is bound to a different implementation manifest",
                status="runtime_budget_binding_mismatch",
            )


@dataclass(frozen=True)
class RuntimeMeasurement:
    wall_millis: float
    cpu_millis: float
    peak_rss_delta_bytes: int
    baseline_rss_bytes: int
    peak_rss_bytes: int
    measurement_version: str = "1"

    def __post_init__(self) -> None:
        if self.measurement_version != "1":
            raise RuntimeBudgetError("unsupported runtime measurement version", status="runtime_measurement_invalid")
        if self.wall_millis < 0 or self.cpu_millis < 0:
            raise RuntimeBudgetError("runtime measurement time values must be non-negative", status="runtime_measurement_invalid")
        if self.peak_rss_delta_bytes < 0 or self.baseline_rss_bytes < 0 or self.peak_rss_bytes < 0:
            raise RuntimeBudgetError("runtime measurement memory values must be non-negative", status="runtime_measurement_invalid")

    def violations(self, budget: RuntimeBudgetProfile) -> tuple[str, ...]:
        failures: list[str] = []
        if self.peak_rss_delta_bytes > budget.max_peak_rss_delta_bytes:
            failures.append("peak_rss_delta")
        if self.wall_millis > budget.max_wall_millis:
            failures.append("wall_time")
        if self.cpu_millis > budget.max_cpu_millis:
            failures.append("cpu_time")
        return tuple(failures)

    def as_dict(self) -> dict[str, Any]:
        return {
            "measurement_version": self.measurement_version,
            "wall_millis": round(float(self.wall_millis), 6),
            "cpu_millis": round(float(self.cpu_millis), 6),
            "peak_rss_delta_bytes": int(self.peak_rss_delta_bytes),
            "baseline_rss_bytes": int(self.baseline_rss_bytes),
            "peak_rss_bytes": int(self.peak_rss_bytes),
        }


T = TypeVar("T")


class ProcessRuntimeObserver:
    """Sample current-process RSS while measuring wall/CPU time.

    RSS sampling uses psutil when available.  It is intentionally lazy-imported so
    Experiments 021-039 remain importable without the optional Experiment 040
    dependency.  The observer measures the whole process; production-grade hard
    isolation is explicitly left for a future worker/sandbox experiment.
    """

    def __init__(self, *, sample_interval_seconds: float = 0.001) -> None:
        if sample_interval_seconds <= 0:
            raise RuntimeBudgetError("sample interval must be positive", status="runtime_measurement_invalid")
        self.sample_interval_seconds = float(sample_interval_seconds)

    @staticmethod
    def _process_rss_reader() -> Callable[[], int]:
        try:
            import psutil  # type: ignore
        except Exception as exc:  # pragma: no cover - environment-dependent
            raise RuntimeBudgetError(
                "measured runtime budgets require the optional 'psutil' package",
                status="runtime_measurement_unavailable",
            ) from exc
        process = psutil.Process()
        return lambda: int(process.memory_info().rss)

    def measure(self, operation: Callable[[], T]) -> tuple[T, RuntimeMeasurement]:
        rss = self._process_rss_reader()
        baseline = max(0, rss())
        peak = baseline
        stop = threading.Event()
        sampler_error: list[BaseException] = []

        def sample() -> None:
            nonlocal peak
            try:
                while not stop.wait(self.sample_interval_seconds):
                    peak = max(peak, rss())
            except BaseException as exc:  # pragma: no cover - defensive
                sampler_error.append(exc)
                stop.set()

        sampler = threading.Thread(target=sample, name="vdnc-runtime-rss-sampler", daemon=True)
        wall_start = time.perf_counter_ns()
        cpu_start = time.process_time_ns()
        sampler.start()
        try:
            result = operation()
        finally:
            cpu_end = time.process_time_ns()
            wall_end = time.perf_counter_ns()
            try:
                peak = max(peak, rss())
            finally:
                stop.set()
                sampler.join(timeout=max(0.1, self.sample_interval_seconds * 4))
        if sampler_error:
            raise RuntimeBudgetError(
                f"runtime RSS sampler failed: {sampler_error[0]}",
                status="runtime_measurement_unavailable",
            )
        return result, RuntimeMeasurement(
            wall_millis=(wall_end - wall_start) / 1_000_000,
            cpu_millis=(cpu_end - cpu_start) / 1_000_000,
            peak_rss_delta_bytes=max(0, peak - baseline),
            baseline_rss_bytes=baseline,
            peak_rss_bytes=peak,
        )


class ScriptedRuntimeObserver:
    """Deterministic observer used by boundary/unit tests."""

    def __init__(self, measurements: list[RuntimeMeasurement]) -> None:
        self.measurements = list(measurements)
        self.calls = 0

    def measure(self, operation: Callable[[], T]) -> tuple[T, RuntimeMeasurement]:
        if not self.measurements:
            raise RuntimeBudgetError("scripted runtime measurement exhausted", status="runtime_measurement_unavailable")
        result = operation()
        measurement = self.measurements.pop(0)
        self.calls += 1
        return result, measurement
