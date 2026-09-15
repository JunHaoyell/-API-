from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import Any, Callable, Sequence

from .backends import OllamaBackend
from .capabilities import build_default_registry
from .compiler import SemanticCompiler
from .runtime import ExecutionFailed, NeuralCapabilityVM
from .router import DifficultyRouter, RequestRiskRouter
from .schema import AcceptanceRule, TaskProgram
from .verification import normalize_for_rules, verify


@dataclass(frozen=True)
class BenchmarkCase:
    id: str
    request: str
    acceptance: tuple[AcceptanceRule, ...]
    program: TaskProgram | None = None
    required_capabilities: tuple[str, ...] = ()
    expected_vm_route: bool | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BenchmarkCase":
        raw_program = data.get("program")
        return cls(
            id=str(data["id"]),
            request=str(data["request"]),
            acceptance=tuple(
                AcceptanceRule.from_dict(rule) for rule in data.get("acceptance", [])
            ),
            program=TaskProgram.from_dict(raw_program)
            if isinstance(raw_program, dict)
            else None,
            required_capabilities=tuple(
                str(item) for item in data.get("required_capabilities", [])
            ),
            expected_vm_route=(
                bool(data["expected_vm_route"])
                if isinstance(data.get("expected_vm_route"), bool)
                else None
            ),
        )


@dataclass(frozen=True)
class BenchmarkResult:
    case_id: str
    model: str
    mode: str
    trial: int
    passed: bool
    elapsed_seconds: float
    model_calls: int
    prompt_tokens: int
    output_tokens: int
    retries: int
    fallbacks: int
    output: str
    error: str | None = None
    compiled_program: dict[str, Any] | None = None
    normalizations: int = 0
    seed: int | None = None
    temperature: float | None = None
    attempt_trace: dict[str, list[dict[str, Any]]] | None = None
    outcome: str = "completed"
    route_trace: dict[str, list[dict[str, Any]]] | None = None
    capability_switches: int = 0

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def load_cases(path: Path) -> list[BenchmarkCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("benchmark file must contain a non-empty JSON list")
    return [BenchmarkCase.from_dict(item) for item in data]


class BenchmarkRunner:
    def __init__(
        self,
        backend_factory: Callable[[str], OllamaBackend],
        compiler_attempts: int = 3,
    ) -> None:
        if compiler_attempts < 1:
            raise ValueError("compiler_attempts must be at least 1")
        self.backend_factory = backend_factory
        self.compiler_attempts = compiler_attempts
        self.startup_metrics: list[dict[str, Any]] = []

    def run(
        self,
        cases: list[BenchmarkCase],
        models: list[str],
        repetitions: int = 1,
        modes: Sequence[str] | None = None,
        on_progress: Callable[[str], None] | None = None,
        warmup: bool = True,
        seeds: Sequence[int] | None = None,
    ) -> list[BenchmarkResult]:
        if repetitions < 1:
            raise ValueError("repetitions must be at least 1")
        trial_seeds: list[int | None] = (
            list(seeds) if seeds is not None else [None] * repetitions
        )
        if not trial_seeds:
            raise ValueError("seeds must contain at least one value")
        mode_runners = {
            "direct": self._run_direct,
            "vdnc": self._run_vm,
            "adaptive": self._run_adaptive,
            "cascade": self._run_cascade,
            "selective": self._run_selective,
            "routing": self._run_routing,
            "e2e": self._run_e2e,
        }
        selected_modes = tuple(modes or ("direct", "vdnc", "adaptive", "e2e"))
        unknown_modes = sorted(set(selected_modes) - set(mode_runners))
        if unknown_modes:
            raise ValueError("unknown benchmark modes: " + ", ".join(unknown_modes))

        total_runs = sum(
            1
            for _model in models
            for _trial_seed in trial_seeds
            for case in cases
            for mode in selected_modes
            if mode != "e2e" or case.required_capabilities
        )
        completed_runs = 0
        results: list[BenchmarkResult] = []
        self.startup_metrics.clear()
        for model in models:
            backend = self.backend_factory(model)
            needs_model = any(mode != "routing" for mode in selected_modes)
            if warmup and needs_model:
                if on_progress:
                    on_progress(f"正在预热模型 {model}…")
                self.startup_metrics.append(self._warmup(model, backend))
            else:
                self.startup_metrics.append(
                    {
                        "model": model,
                        "elapsed_seconds": 0.0,
                        "model_calls": 0,
                        "prompt_tokens": 0,
                        "output_tokens": 0,
                        "skipped": True,
                    }
                )
            for trial, trial_seed in enumerate(trial_seeds, start=1):
                if trial_seed is not None:
                    backend.seed = trial_seed
                for case_index, case in enumerate(cases):
                    case_modes = [
                        mode
                        for mode in selected_modes
                        if mode != "e2e" or case.required_capabilities
                    ]
                    if not case_modes:
                        continue
                    offset = (trial - 1 + case_index) % len(case_modes)
                    ordered_modes = case_modes[offset:] + case_modes[:offset]
                    for mode in ordered_modes:
                        if on_progress:
                            trial_label = f"第{trial}轮"
                            if trial_seed is not None:
                                trial_label += f"(seed={trial_seed})"
                            on_progress(
                                f"[{completed_runs + 1}/{total_runs}] "
                                f"{model} {trial_label} {case.id}/{mode}…"
                            )
                        result = mode_runners[mode](case, model, backend, trial)
                        results.append(result)
                        completed_runs += 1
                        if on_progress:
                            status = "通过" if result.passed else "失败"
                            on_progress(
                                f"[{completed_runs}/{total_runs}] {status} "
                                f"({result.elapsed_seconds:.2f}秒，{result.model_calls}次模型调用)"
                            )
        return results

    @staticmethod
    def _warmup(model: str, backend: OllamaBackend) -> dict[str, Any]:
        started = perf_counter()
        backend.generate_prompt("只回答：准备完成")
        metrics = list(backend.metrics)
        elapsed = perf_counter() - started
        startup = {
            "model": model,
            "elapsed_seconds": round(elapsed, 4),
            "model_calls": len(metrics),
            "prompt_tokens": sum(item.prompt_tokens or 0 for item in metrics),
            "output_tokens": sum(item.output_tokens or 0 for item in metrics),
        }
        backend.metrics.clear()
        return startup

    @staticmethod
    def _run_direct(
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        before = len(backend.metrics)
        started = perf_counter()
        output = ""
        error = None
        try:
            output = backend.generate_prompt(
                "直接完成用户任务。只返回最终答案，不要解释你的思考过程。\n"
                f"用户任务：{case.request}"
            )
            passed = verify(output, case.acceptance).passed
        except RuntimeError as exc:
            passed = False
            error = str(exc)
        return _result(
            case, model, "direct", trial, passed, perf_counter() - started,
            backend, before, 0, 0, output, error
        )

    def _run_vm(
        self,
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        before = len(backend.metrics)
        started = perf_counter()
        output = ""
        retries = 0
        error = None
        program = None
        attempt_trace = None
        route_trace = None
        capability_switches = 0
        outcome = None
        try:
            program = case.program or SemanticCompiler(
                backend, max_attempts=self.compiler_attempts
            ).compile(case.request)
            report = NeuralCapabilityVM(build_default_registry(backend)).run(program)
            attempt_trace = _execution_trace(report)
            route_trace = _execution_routes(report)
            capability_switches = _capability_switches(report.steps)
            output = str(report.final_output)
            retries = _retry_count(report.steps)
            passed = verify(output, case.acceptance).passed
        except RuntimeError as exc:
            passed = False
            error = str(exc)
            outcome = exc.status if isinstance(exc, ExecutionFailed) else "execution_error"
            if isinstance(exc, ExecutionFailed) and exc.steps:
                attempt_trace = _steps_trace(exc.steps)
                route_trace = _routes_trace(exc.steps)
                capability_switches = _capability_switches(exc.steps)
                retries = _retry_count(exc.steps)
            if program is not None and attempt_trace is None:
                model_steps = sum(
                    step.capability == "model.text" for step in program.steps
                )
                calls = len(backend.metrics) - before
                retries = max(retries, max(0, calls - model_steps))
        return _result(
            case, model, "vdnc", trial, passed, perf_counter() - started,
            backend, before, retries, 0, output, error,
            attempt_trace=attempt_trace,
            outcome=outcome,
            route_trace=route_trace,
            capability_switches=capability_switches,
        )

    def _run_adaptive(
        self,
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        before = len(backend.metrics)
        started = perf_counter()
        output = ""
        retries = 0
        fallbacks = 0
        normalizations = 0
        error = None
        attempt_trace = None
        route_trace = None
        capability_switches = 0
        outcome = None
        try:
            decision = DifficultyRouter.decide(case.request)
            if decision.use_vm:
                fallbacks = 1
                program = case.program or SemanticCompiler(
                    backend, max_attempts=self.compiler_attempts
                ).compile(case.request)
                report = NeuralCapabilityVM(build_default_registry(backend)).run(program)
                attempt_trace = _execution_trace(report)
                route_trace = _execution_routes(report)
                capability_switches = _capability_switches(report.steps)
                output = str(report.final_output)
                retries = _retry_count(report.steps)
                passed = verify(output, case.acceptance).passed
            else:
                output = backend.generate_prompt(
                    "直接完成用户任务。只返回最终答案，不要解释你的思考过程。\n"
                    f"用户任务：{case.request}"
                )
                passed = verify(output, case.acceptance).passed
                if not passed:
                    fallbacks = 1
                    program = case.program or SemanticCompiler(
                        backend, max_attempts=self.compiler_attempts
                    ).compile(case.request)
                    report = NeuralCapabilityVM(build_default_registry(backend)).run(program)
                    attempt_trace = _execution_trace(report)
                    route_trace = _execution_routes(report)
                    capability_switches = _capability_switches(report.steps)
                    output = str(report.final_output)
                    retries = _retry_count(report.steps)
                    passed = verify(output, case.acceptance).passed
        except RuntimeError as exc:
            passed = False
            error = str(exc)
            outcome = exc.status if isinstance(exc, ExecutionFailed) else "execution_error"
            if isinstance(exc, ExecutionFailed) and exc.steps:
                attempt_trace = _steps_trace(exc.steps)
                route_trace = _routes_trace(exc.steps)
                capability_switches = _capability_switches(exc.steps)
                retries = _retry_count(exc.steps)
        return _result(
            case, model, "adaptive", trial, passed, perf_counter() - started,
            backend, before, retries, fallbacks, output, error,
            attempt_trace=attempt_trace,
            outcome=outcome,
            route_trace=route_trace,
            capability_switches=capability_switches,
        )

    def _run_e2e(
        self,
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        before = len(backend.metrics)
        started = perf_counter()
        output = ""
        retries = 0
        error = None
        compiled_program = None
        attempt_trace = None
        route_trace = None
        capability_switches = 0
        outcome = None
        try:
            program = SemanticCompiler(
                backend, max_attempts=self.compiler_attempts
            ).compile(case.request)
            compiled_program = _program_as_dict(program)
            actual_capabilities = {
                capability
                for step in program.steps
                for capability in (step.capability, *step.fallback_capabilities)
            }
            missing = set(case.required_capabilities) - actual_capabilities
            if missing:
                raise RuntimeError(
                    "编译结果缺少基准要求的能力：" + ", ".join(sorted(missing))
                )
            report = NeuralCapabilityVM(build_default_registry(backend)).run(program)
            attempt_trace = _execution_trace(report)
            route_trace = _execution_routes(report)
            capability_switches = _capability_switches(report.steps)
            output = str(report.final_output)
            retries = _retry_count(report.steps)
            passed = verify(output, case.acceptance).passed
        except RuntimeError as exc:
            passed = False
            error = str(exc)
            outcome = exc.status if isinstance(exc, ExecutionFailed) else "execution_error"
            if isinstance(exc, ExecutionFailed) and exc.steps:
                attempt_trace = _steps_trace(exc.steps)
                route_trace = _routes_trace(exc.steps)
                capability_switches = _capability_switches(exc.steps)
                retries = _retry_count(exc.steps)
        return _result(
            case, model, "e2e", trial, passed, perf_counter() - started,
            backend, before, retries, 1, output, error, compiled_program,
            attempt_trace=attempt_trace,
            outcome=outcome,
            route_trace=route_trace,
            capability_switches=capability_switches,
        )

    def _run_cascade(
        self,
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        before = len(backend.metrics)
        started = perf_counter()
        output = ""
        retries = 0
        fallbacks = 0
        normalizations = 0
        error = None
        program = None
        attempt_trace = None
        route_trace = None
        capability_switches = 0
        outcome = None
        try:
            output = backend.generate_prompt(
                "直接完成用户任务。只返回最终答案，不要解释你的思考过程。\n"
                f"用户任务：{case.request}"
            )
            direct_verification = verify(output, case.acceptance)
            passed = direct_verification.passed
            direct_failures = direct_verification.failures
            if not passed:
                normalized = normalize_for_rules(output, case.acceptance)
                if normalized != output:
                    normalized_verification = verify(normalized, case.acceptance)
                    if normalized_verification.passed:
                        output = str(normalized)
                        passed = True
                        normalizations = 1
                    else:
                        output = str(normalized)
                        direct_failures = normalized_verification.failures
            if not passed:
                fallbacks = 1
                program = case.program or SemanticCompiler(
                    backend, max_attempts=self.compiler_attempts
                ).compile(case.request)
                seed_feedback = list(direct_failures)
                seed_feedback.append(f"待修复候选：{output[:500]}")
                report = NeuralCapabilityVM(build_default_registry(backend)).run(
                    program,
                    initial_feedback={program.final_step: seed_feedback},
                )
                attempt_trace = _execution_trace(report)
                route_trace = _execution_routes(report)
                capability_switches = _capability_switches(report.steps)
                output = str(report.final_output)
                retries = _retry_count(report.steps)
                passed = verify(output, case.acceptance).passed
        except RuntimeError as exc:
            passed = False
            error = str(exc)
            outcome = exc.status if isinstance(exc, ExecutionFailed) else "execution_error"
            if isinstance(exc, ExecutionFailed) and exc.steps:
                attempt_trace = _steps_trace(exc.steps)
                route_trace = _routes_trace(exc.steps)
                capability_switches = _capability_switches(exc.steps)
            if program is not None and attempt_trace is None:
                direct_calls = 1
                model_steps = sum(
                    step.capability == "model.text" for step in program.steps
                )
                calls = len(backend.metrics) - before - direct_calls
                retries = max(retries, max(0, calls - model_steps))
        return _result(
            case, model, "cascade", trial, passed, perf_counter() - started,
            backend, before, retries, fallbacks, output, error,
            normalizations=normalizations,
            attempt_trace=attempt_trace,
            outcome=outcome,
            route_trace=route_trace,
            capability_switches=capability_switches,
        )

    def _run_selective(
        self,
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        decision = RequestRiskRouter.decide(case.request)
        if decision.use_vm:
            result = self._run_vm(case, model, backend, trial)
            return replace(result, mode="selective", fallbacks=1)
        result = self._run_cascade(case, model, backend, trial)
        return replace(result, mode="selective")

    @staticmethod
    def _run_routing(
        case: BenchmarkCase,
        model: str,
        backend: OllamaBackend,
        trial: int,
    ) -> BenchmarkResult:
        started = perf_counter()
        before = len(backend.metrics)
        decision = RequestRiskRouter.decide(case.request)
        if case.expected_vm_route is None:
            return _result(
                case, model, "routing", trial, False, perf_counter() - started,
                backend, before, 0, int(decision.use_vm), decision.reason,
                "routing case requires expected_vm_route",
            )
        return _result(
            case, model, "routing", trial,
            decision.use_vm == case.expected_vm_route,
            perf_counter() - started,
            backend, before, 0, int(decision.use_vm), decision.reason, None,
        )


def _result(
    case: BenchmarkCase,
    model: str,
    mode: str,
    trial: int,
    passed: bool,
    elapsed: float,
    backend: OllamaBackend,
    metrics_start: int,
    retries: int,
    fallbacks: int,
    output: str,
    error: str | None,
    compiled_program: dict[str, Any] | None = None,
    normalizations: int = 0,
    attempt_trace: dict[str, list[dict[str, Any]]] | None = None,
    outcome: str | None = None,
    route_trace: dict[str, list[dict[str, Any]]] | None = None,
    capability_switches: int = 0,
) -> BenchmarkResult:
    metrics = backend.metrics[metrics_start:]
    return BenchmarkResult(
        case_id=case.id,
        model=model,
        mode=mode,
        trial=trial,
        passed=passed,
        elapsed_seconds=round(elapsed, 4),
        model_calls=len(metrics),
        prompt_tokens=sum(item.prompt_tokens or 0 for item in metrics),
        output_tokens=sum(item.output_tokens or 0 for item in metrics),
        retries=retries,
        fallbacks=fallbacks,
        output=output,
        error=error,
        compiled_program=compiled_program,
        normalizations=normalizations,
        seed=getattr(backend, "seed", None),
        temperature=getattr(backend, "temperature", None),
        attempt_trace=attempt_trace,
        outcome=outcome or ("completed" if passed else (
            "verification_failed" if error is None else "execution_error"
        )),
        route_trace=route_trace,
        capability_switches=capability_switches,
    )


def _execution_trace(report: Any) -> dict[str, list[dict[str, Any]]]:
    return _steps_trace(report.steps)


def _steps_trace(steps: Any) -> dict[str, list[dict[str, Any]]]:
    return {
        step_id: [
            {
                "attempt": attempt.attempt,
                "capability": attempt.capability,
                "contract_status": attempt.contract_status,
                "contract_fingerprint": attempt.contract_fingerprint,
                "manifest_status": attempt.manifest_status,
                "manifest_digest": attempt.manifest_digest,
                "input_schema_status": attempt.input_schema_status,
                "output_schema_status": attempt.output_schema_status,
                "output": attempt.output,
                "passed": attempt.passed,
                "failures": list(attempt.failures),
                "status": attempt.status,
            }
            for attempt in step_report.attempts
        ]
        for step_id, step_report in steps.items()
    }


def _execution_routes(report: Any) -> dict[str, list[dict[str, Any]]]:
    return _routes_trace(report.steps)


def _routes_trace(steps: Any) -> dict[str, list[dict[str, Any]]]:
    return {
        step_id: [
            {
                "capability": route.capability,
                "contract_status": route.contract_status,
                "contract_fingerprint": route.contract_fingerprint,
                "manifest_status": route.manifest_status,
                "manifest_digest": route.manifest_digest,
                "input_schema_status": route.input_schema_status,
                "output_schema_status": route.output_schema_status,
                "outcome": route.outcome,
                "action": route.action,
                "next_capability": route.next_capability,
                "reason": route.reason,
            }
            for route in step_report.routes
        ]
        for step_id, step_report in steps.items()
    }


def _capability_switches(steps: Any) -> int:
    return sum(
        route.action == "fallback"
        for step_report in steps.values()
        for route in step_report.routes
    )


def _retry_count(steps: Any) -> int:
    return sum(
        route.action == "retry"
        for step_report in steps.values()
        for route in step_report.routes
    )


def _program_as_dict(program: TaskProgram) -> dict[str, Any]:
    return {
        "version": program.version,
        "goal": program.goal,
        "final_step": program.final_step,
        "steps": [
            {
                "id": step.id,
                "capability": step.capability,
                "fallback_capabilities": list(step.fallback_capabilities),
                "capability_contract": (
                    step.capability_contract.as_dict()
                    if step.capability_contract is not None
                    else None
                ),
                "capability_manifest": (
                    step.capability_manifest.as_dict()
                    if step.capability_manifest is not None
                    else None
                ),
                "implementation_manifests": [
                    item.as_dict() for item in step.implementation_manifests
                ],
                "instruction": step.instruction,
                "input": step.input,
                "depends_on": list(step.depends_on),
                "control_dependencies": list(step.control_dependencies),
                "max_attempts": step.max_attempts,
                "acceptance": [
                    {"type": rule.type, "value": rule.value}
                    for rule in step.acceptance
                ],
            }
            for step in program.steps
        ],
    }


def summarize(results: list[BenchmarkResult]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[BenchmarkResult]] = {}
    for result in results:
        groups.setdefault((result.model, result.mode), []).append(result)

    rows: list[dict[str, Any]] = []
    for (model, mode), items in groups.items():
        rows.append(
            {
                "model": model,
                "mode": mode,
                "passed": sum(item.passed for item in items),
                "total": len(items),
                "pass_rate": round(sum(item.passed for item in items) / len(items), 4),
                "elapsed_seconds": round(sum(item.elapsed_seconds for item in items), 4),
                "average_seconds": round(
                    sum(item.elapsed_seconds for item in items) / len(items), 4
                ),
                "model_calls": sum(item.model_calls for item in items),
                "prompt_tokens": sum(item.prompt_tokens for item in items),
                "output_tokens": sum(item.output_tokens for item in items),
                "retries": sum(item.retries for item in items),
                "fallbacks": sum(item.fallbacks for item in items),
                "zero_model_tasks": sum(item.model_calls == 0 for item in items),
                "normalizations": sum(item.normalizations for item in items),
                "capability_switches": sum(item.capability_switches for item in items),
                "outcomes": {
                    outcome: sum(item.outcome == outcome for item in items)
                    for outcome in sorted({item.outcome for item in items})
                },
            }
        )
    return rows
