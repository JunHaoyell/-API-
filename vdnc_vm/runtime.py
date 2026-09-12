from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .capabilities import (
    CapabilityArtifactError,
    CapabilityError,
    CapabilityRegistry,
    CapabilitySchemaError,
    CapabilityVerifierError,
)
from .router import OutcomeRouter, OutcomeRoutingDecision
from .schema import StepSpec, TaskProgram


class ExecutionFailed(RuntimeError):
    def __init__(
        self, message: str, step_report: "StepReport | None" = None,
        status: str = "execution_error", step_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.step_report = step_report
        self.status = status
        self.step_id = step_id
        self.steps: dict[str, StepReport] = {}


@dataclass(frozen=True)
class AttemptRecord:
    attempt: int
    capability: str
    contract_status: str
    contract_fingerprint: str | None
    input_schema_status: str
    output_schema_status: str
    output: Any
    passed: bool
    failures: tuple[str, ...]
    status: str
    manifest_status: str = "unbound"
    manifest_digest: str | None = None
    verifier_status: str = "legacy_unchecked"
    verifier_profile_digest: str | None = None
    implementation_status: str = "legacy_unbound"
    implementation_manifest_digest: str | None = None
    artifact_digests: tuple[str, ...] = ()


@dataclass(frozen=True)
class RouteRecord:
    capability: str
    contract_status: str
    contract_fingerprint: str | None
    input_schema_status: str
    output_schema_status: str
    outcome: str
    action: str
    next_capability: str | None
    reason: str
    manifest_status: str = "unbound"
    manifest_digest: str | None = None
    verifier_status: str = "legacy_unchecked"
    verifier_profile_digest: str | None = None
    implementation_status: str = "legacy_unbound"
    implementation_manifest_digest: str | None = None
    artifact_digests: tuple[str, ...] = ()


@dataclass
class StepReport:
    step_id: str
    attempts: list[AttemptRecord] = field(default_factory=list)
    routes: list[RouteRecord] = field(default_factory=list)
    selected_capability: str | None = None
    selected_contract_fingerprint: str | None = None
    selected_manifest_digest: str | None = None
    selected_verifier_profile_digest: str | None = None
    selected_implementation_manifest_digest: str | None = None
    selected_artifact_digests: tuple[str, ...] = ()
    selected_runtime_budget_profile_digest: str | None = None
    selected_runtime_measurement: dict[str, Any] | None = None
    requested_capability: str | None = None
    resolution_mode: str = "declared_implementation"
    resolved_candidates: tuple[str, ...] = ()
    resolution_rejections: tuple[tuple[str, str], ...] = ()

    @property
    def output(self) -> Any:
        return self.attempts[-1].output


@dataclass(frozen=True)
class ExecutionReport:
    goal: str
    final_output: Any
    steps: dict[str, StepReport]


@dataclass
class NeuralCapabilityVM:
    registry: CapabilityRegistry

    def run(
        self,
        program: TaskProgram,
        initial_feedback: dict[str, list[str]] | None = None,
    ) -> ExecutionReport:
        outputs: dict[str, Any] = {}
        reports: dict[str, StepReport] = {}
        steps_by_id = {step.id: step for step in program.steps}
        initial_feedback = initial_feedback or {}

        for step in program.execution_order():
            context = {
                dependency: self._evidence(
                    steps_by_id[dependency], reports[dependency]
                )
                for dependency in step.data_dependencies
            }
            try:
                reports[step.id] = report = self._run_step(
                    step, context, initial_feedback.get(step.id, [])
                )
            except ExecutionFailed as exc:
                if exc.step_report is not None:
                    reports[step.id] = exc.step_report
                exc.steps = dict(reports)
                raise
            outputs[step.id] = report.output

        return ExecutionReport(
            goal=program.goal,
            final_output=outputs[program.final_step],
            steps=reports,
        )

    def _run_step(
        self,
        step: StepSpec,
        context: dict[str, Any],
        initial_feedback: list[str] | None = None,
    ) -> StepReport:
        report = StepReport(step_id=step.id, requested_capability=step.capability)
        feedback = list(initial_feedback or [])
        resolution = None
        if self.registry.is_installed(step.capability):
            capabilities = (step.capability, *step.fallback_capabilities)
        elif (
            step.capability_manifest is not None
            and step.capability_manifest.capability_id == step.capability
        ):
            resolution = self.registry.resolve_capability(
                step.capability, step.capability_manifest
            )
            report.resolution_mode = "capability_resolver"
            report.resolved_candidates = resolution.implementation_ids
            report.resolution_rejections = resolution.rejected
            explicit = tuple(
                item for item in step.fallback_capabilities
                if item not in resolution.implementation_ids
            )
            capabilities = (*resolution.implementation_ids, *explicit)
            if not capabilities:
                raise ExecutionFailed(
                    f"step {step.id!r} could not resolve capability {step.capability!r}",
                    report, status="capability_resolution_failed", step_id=step.id,
                )
        else:
            capabilities = (step.capability, *step.fallback_capabilities)

        resolved_ids = set(resolution.implementation_ids) if resolution is not None else set()
        for capability_index, capability in enumerate(capabilities):
            active_step = replace(step, capability=capability, fallback_capabilities=())
            if capability in resolved_ids and active_step.implementation_manifest_for(capability) is None:
                # Trusted discovery supplies the exact implementation manifest only
                # after resolver preflight. The application remains bound solely to
                # the abstract Capability Manifest.
                active_step = replace(
                    active_step,
                    implementation_manifests=(
                        self.registry.implementation_manifests[capability],
                    ),
                )
            contract_status, contract_fingerprint = self.registry.contract_status(
                capability, step.capability_contract
            )
            manifest_status, manifest_digest = self.registry.manifest_status(
                capability, step.capability_manifest
            )
            verifier_status, verifier_profile_digest = self.registry.verifier_status(
                capability,
                step.capability_contract,
                step.capability_manifest,
                step.acceptance,
            )
            expected_implementation = active_step.implementation_manifest_for(capability)
            implementation_status, implementation_manifest_digest, artifact_digests = (
                self.registry.implementation_status(capability, expected_implementation)
            )
            next_capability = (
                capabilities[capability_index + 1]
                if capability_index + 1 < len(capabilities)
                else None
            )
            fallback_available = next_capability is not None

            for capability_attempt in range(1, step.max_attempts + 1):
                input_schema_status = (
                    "not_checked" if step.capability_contract is not None
                    else "legacy_unchecked"
                )
                output_schema_status = input_schema_status
                try:
                    output = self.registry.execute(capability, active_step, context, feedback)
                    if expected_implementation is not None:
                        implementation_status, implementation_manifest_digest, artifact_digests = (
                            self.registry.implementation_status(capability, expected_implementation)
                        )
                except CapabilityArtifactError as exc:
                    implementation_status = exc.status
                    decision = OutcomeRouter.decide(
                        exc.status,
                        attempts_remaining=False,
                        fallback_available=fallback_available,
                    )
                    self._record_route(
                        report, capability, contract_status, contract_fingerprint,
                        input_schema_status, output_schema_status,
                        exc.status, decision,
                        next_capability if decision.action == "fallback" else None,
                        manifest_status=manifest_status,
                        manifest_digest=manifest_digest,
                        verifier_status=verifier_status,
                        verifier_profile_digest=verifier_profile_digest,
                        implementation_status=implementation_status,
                        implementation_manifest_digest=implementation_manifest_digest,
                        artifact_digests=artifact_digests,
                    )
                    if decision.action == "fallback":
                        feedback.append(f"能力 {capability} 的 artifact/implementation 验证失败：{exc}")
                        break
                    raise ExecutionFailed(
                        f"step {step.id!r} artifact identity boundary failed: {exc}", report,
                        status=exc.status, step_id=step.id,
                    ) from exc
                except CapabilityVerifierError as exc:
                    if exc.status == "verifier_unavailable":
                        verifier_status = "verifier_unavailable"
                    elif exc.status == "verifier_binding_mismatch":
                        verifier_status = "binding_mismatch"
                    elif exc.status == "verifier_policy_failed":
                        verifier_status = "policy_failed"
                    elif exc.status == "verifier_error":
                        verifier_status = "error"
                    decision = OutcomeRouter.decide(
                        exc.status,
                        attempts_remaining=False,
                        fallback_available=fallback_available,
                    )
                    self._record_route(
                        report, capability, contract_status, contract_fingerprint,
                        input_schema_status, output_schema_status,
                        exc.status, decision,
                        next_capability if decision.action == "fallback" else None,
                        manifest_status=manifest_status,
                        manifest_digest=manifest_digest,
                        verifier_status=verifier_status,
                        verifier_profile_digest=verifier_profile_digest,
                        implementation_status=implementation_status,
                        implementation_manifest_digest=implementation_manifest_digest,
                        artifact_digests=artifact_digests,
                    )
                    if decision.action == "fallback":
                        feedback.append(f"能力 {capability} 的 verifier 不可用：{exc}")
                        break
                    raise ExecutionFailed(
                        f"step {step.id!r} verifier boundary failed: {exc}", report,
                        status=exc.status, step_id=step.id,
                    ) from exc
                except CapabilitySchemaError as exc:
                    if exc.phase == "input":
                        input_schema_status = (
                            "unavailable" if exc.status == "schema_unavailable" else "invalid"
                        )
                    else:
                        input_schema_status = "valid"
                        output_schema_status = (
                            "unavailable" if exc.status == "schema_unavailable" else "invalid"
                        )
                        report.attempts.append(
                            AttemptRecord(
                                attempt=len(report.attempts) + 1,
                                capability=capability,
                                contract_status=contract_status,
                                contract_fingerprint=contract_fingerprint,
                                input_schema_status=input_schema_status,
                                output_schema_status=output_schema_status,
                                output=exc.output,
                                passed=False,
                                failures=(str(exc),),
                                status=exc.status,
                                manifest_status=manifest_status,
                                manifest_digest=manifest_digest,
                                verifier_status=verifier_status,
                                verifier_profile_digest=verifier_profile_digest,
                                implementation_status=implementation_status,
                                implementation_manifest_digest=implementation_manifest_digest,
                                artifact_digests=artifact_digests,
                            )
                        )
                    decision = OutcomeRouter.decide(
                        exc.status,
                        attempts_remaining=False,
                        fallback_available=fallback_available,
                    )
                    self._record_route(
                        report, capability, contract_status, contract_fingerprint,
                        input_schema_status, output_schema_status,
                        exc.status, decision,
                        next_capability if decision.action == "fallback" else None,
                        manifest_status=manifest_status,
                        manifest_digest=manifest_digest,
                        verifier_status=verifier_status,
                        verifier_profile_digest=verifier_profile_digest,
                        implementation_status=implementation_status,
                        implementation_manifest_digest=implementation_manifest_digest,
                        artifact_digests=artifact_digests,
                    )
                    if decision.action == "fallback":
                        feedback.append(f"能力 {capability} 的输出违反 Schema：{exc}")
                        break
                    raise ExecutionFailed(
                        f"step {step.id!r} schema boundary failed: {exc}", report,
                        status=exc.status, step_id=step.id,
                    ) from exc
                except CapabilityError as exc:
                    if (
                        step.capability_contract is not None
                        and contract_status == "verified"
                        and (step.capability_manifest is None or manifest_status == "verified")
                        and verifier_status == "verified"
                    ):
                        input_schema_status = "valid"
                    decision = OutcomeRouter.decide(
                        "capability_error",
                        attempts_remaining=False,
                        fallback_available=fallback_available,
                    )
                    self._record_route(
                        report, capability, contract_status, contract_fingerprint,
                        input_schema_status, output_schema_status,
                        "capability_error", decision,
                        next_capability if decision.action == "fallback" else None,
                        manifest_status=manifest_status,
                        manifest_digest=manifest_digest,
                        verifier_status=verifier_status,
                        verifier_profile_digest=verifier_profile_digest,
                        implementation_status=implementation_status,
                        implementation_manifest_digest=implementation_manifest_digest,
                        artifact_digests=artifact_digests,
                    )
                    if decision.action == "fallback":
                        feedback.append(f"能力 {capability} 不可用：{exc}")
                        break
                    raise ExecutionFailed(
                        f"step {step.id!r} capability failed: {exc}", report,
                        status="capability_error", step_id=step.id,
                    ) from exc

                if step.capability_contract is not None:
                    input_schema_status = "valid"
                    output_schema_status = "valid"
                try:
                    output, result = self.registry.verify_output(
                        capability, active_step, output, context
                    )
                except CapabilityVerifierError as exc:
                    verifier_status = "error" if exc.status == "verifier_error" else verifier_status
                    report.attempts.append(
                        AttemptRecord(
                            attempt=len(report.attempts) + 1,
                            capability=capability,
                            contract_status=contract_status,
                            contract_fingerprint=contract_fingerprint,
                            input_schema_status=input_schema_status,
                            output_schema_status=output_schema_status,
                            output=exc.output,
                            passed=False,
                            failures=(str(exc),),
                            status=exc.status,
                            manifest_status=manifest_status,
                            manifest_digest=manifest_digest,
                            verifier_status=verifier_status,
                            verifier_profile_digest=verifier_profile_digest,
                            implementation_status=implementation_status,
                            implementation_manifest_digest=implementation_manifest_digest,
                            artifact_digests=artifact_digests,
                        )
                    )
                    decision = OutcomeRouter.decide(
                        exc.status,
                        attempts_remaining=False,
                        fallback_available=fallback_available,
                    )
                    self._record_route(
                        report, capability, contract_status, contract_fingerprint,
                        input_schema_status, output_schema_status,
                        exc.status, decision,
                        next_capability if decision.action == "fallback" else None,
                        manifest_status=manifest_status,
                        manifest_digest=manifest_digest,
                        verifier_status=verifier_status,
                        verifier_profile_digest=verifier_profile_digest,
                        implementation_status=implementation_status,
                        implementation_manifest_digest=implementation_manifest_digest,
                        artifact_digests=artifact_digests,
                    )
                    if decision.action == "fallback":
                        feedback.append(f"能力 {capability} 的 verifier 执行失败：{exc}")
                        break
                    raise ExecutionFailed(
                        f"step {step.id!r} verifier execution failed: {exc}", report,
                        status=exc.status, step_id=step.id,
                    ) from exc

                verifier_status = "verified" if step.capability_contract is not None else verifier_status
                report.attempts.append(
                    AttemptRecord(
                        attempt=len(report.attempts) + 1,
                        capability=capability,
                        contract_status=contract_status,
                        contract_fingerprint=contract_fingerprint,
                        input_schema_status=input_schema_status,
                        output_schema_status=output_schema_status,
                        output=output,
                        passed=result.passed,
                        failures=result.failures,
                        status=result.status,
                        manifest_status=manifest_status,
                        manifest_digest=manifest_digest,
                        verifier_status=verifier_status,
                        verifier_profile_digest=verifier_profile_digest,
                        implementation_status=implementation_status,
                        implementation_manifest_digest=implementation_manifest_digest,
                        artifact_digests=artifact_digests,
                    )
                )
                decision = OutcomeRouter.decide(
                    result.status,
                    attempts_remaining=capability_attempt < step.max_attempts,
                    fallback_available=fallback_available,
                )
                self._record_route(
                    report, capability, contract_status, contract_fingerprint,
                    input_schema_status, output_schema_status,
                    result.status, decision,
                    next_capability if decision.action == "fallback" else None,
                    manifest_status=manifest_status,
                    manifest_digest=manifest_digest,
                    verifier_status=verifier_status,
                    verifier_profile_digest=verifier_profile_digest,
                    implementation_status=implementation_status,
                    implementation_manifest_digest=implementation_manifest_digest,
                    artifact_digests=artifact_digests,
                )
                if decision.action == "complete":
                    report.selected_capability = capability
                    report.selected_contract_fingerprint = contract_fingerprint
                    report.selected_manifest_digest = manifest_digest
                    report.selected_verifier_profile_digest = verifier_profile_digest
                    report.selected_implementation_manifest_digest = implementation_manifest_digest
                    report.selected_artifact_digests = artifact_digests
                    budget_profile = self.registry.runtime_budget_profiles.get(capability)
                    measurement = self.registry.last_runtime_measurements.get(capability)
                    isolated_measurement = self.registry.last_isolated_worker_results.get(capability)
                    report.selected_runtime_budget_profile_digest = (
                        budget_profile.digest if budget_profile is not None else None
                    )
                    report.selected_runtime_measurement = (
                        measurement.as_dict() if measurement is not None else
                        dict(isolated_measurement) if isolated_measurement is not None else None
                    )
                    return report
                if decision.action == "retry":
                    feedback = list(result.failures)
                    feedback.append(f"上次输出：{str(output)[:500]}")
                    continue
                if decision.action == "fallback":
                    feedback = list(result.failures)
                    feedback.append(
                        f"能力 {capability} 以 {result.status} 结束；切换到 {next_capability}"
                    )
                    break
                raise ExecutionFailed(
                    f"step {step.id!r} stopped: {result.status}: "
                    + "; ".join(result.failures),
                    report, status=result.status, step_id=step.id,
                )
            else:
                raise AssertionError("outcome router did not terminate capability attempts")

        last_status = report.attempts[-1].status if report.attempts else (
            report.routes[-1].outcome if report.routes else "capability_error"
        )
        raise ExecutionFailed(
            f"step {step.id!r} stopped after all capabilities: {last_status}",
            step_report=report,
            status=last_status,
            step_id=step.id,
        )

    @staticmethod
    def _record_route(
        report: StepReport,
        capability: str,
        contract_status: str,
        contract_fingerprint: str | None,
        input_schema_status: str,
        output_schema_status: str,
        outcome: str,
        decision: OutcomeRoutingDecision,
        next_capability: str | None,
        *,
        manifest_status: str = "unbound",
        manifest_digest: str | None = None,
        verifier_status: str = "legacy_unchecked",
        verifier_profile_digest: str | None = None,
        implementation_status: str = "legacy_unbound",
        implementation_manifest_digest: str | None = None,
        artifact_digests: tuple[str, ...] = (),
    ) -> None:
        report.routes.append(RouteRecord(
            capability=capability,
            contract_status=contract_status,
            contract_fingerprint=contract_fingerprint,
            input_schema_status=input_schema_status,
            output_schema_status=output_schema_status,
            outcome=outcome,
            action=decision.action,
            next_capability=next_capability,
            reason=decision.reason,
            manifest_status=manifest_status,
            manifest_digest=manifest_digest,
            verifier_status=verifier_status,
            verifier_profile_digest=verifier_profile_digest,
            implementation_status=implementation_status,
            implementation_manifest_digest=implementation_manifest_digest,
            artifact_digests=artifact_digests,
        ))

    @staticmethod
    def _evidence(step: StepSpec, report: StepReport) -> dict[str, Any]:
        final_attempt = report.attempts[-1]
        return {
            "step_id": step.id,
            "capability": report.selected_capability or step.capability,
            "declared_capability": step.capability,
            "capability_contract": report.selected_contract_fingerprint,
            "capability_manifest": report.selected_manifest_digest,
            "verifier_profile": report.selected_verifier_profile_digest,
            "implementation_manifest": report.selected_implementation_manifest_digest,
            "artifact_digests": list(report.selected_artifact_digests),
            "schema_validation": {
                "input": final_attempt.input_schema_status,
                "output": final_attempt.output_schema_status,
            },
            "instruction": step.instruction,
            "input": step.input,
            "output": final_attempt.output,
            "verification": {
                "passed": final_attempt.passed,
                "status": final_attempt.status,
                "profile_status": final_attempt.verifier_status,
                "profile_digest": final_attempt.verifier_profile_digest,
                "attempts": len(report.attempts),
                "rules": [
                    {"type": rule.type, "value": rule.value}
                    for rule in step.acceptance
                ],
            },
        }
