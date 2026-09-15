from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .contracts import CapabilityContract, ContractError
from .manifests import CapabilityManifest, ManifestError
from .implementation_manifests import ImplementationManifest, ImplementationManifestError


class ProgramError(ValueError):
    """Raised when task bytecode is invalid."""


@dataclass(frozen=True)
class AcceptanceRule:
    type: str
    value: Any = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AcceptanceRule":
        rule_type = data.get("type")
        if not isinstance(rule_type, str) or not rule_type:
            raise ProgramError("acceptance rule requires a non-empty type")
        return cls(type=rule_type, value=data.get("value"))


@dataclass(frozen=True)
class StepSpec:
    id: str
    capability: str
    fallback_capabilities: tuple[str, ...] = ()
    capability_contract: CapabilityContract | None = None
    capability_manifest: CapabilityManifest | None = None
    implementation_manifests: tuple[ImplementationManifest, ...] = ()
    instruction: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    control_dependencies: tuple[str, ...] = ()
    acceptance: tuple[AcceptanceRule, ...] = ()
    max_attempts: int = 2

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StepSpec":
        step_id = data.get("id")
        capability = data.get("capability")
        if not isinstance(step_id, str) or not step_id:
            raise ProgramError("every step requires a non-empty id")
        if not isinstance(capability, str) or not capability:
            raise ProgramError(f"step {step_id!r} requires a capability")

        max_attempts = data.get("max_attempts", 2)
        if not isinstance(max_attempts, int) or not 1 <= max_attempts <= 10:
            raise ProgramError(f"step {step_id!r} max_attempts must be between 1 and 10")

        raw_dependencies = data.get("depends_on", [])
        raw_acceptance = data.get("acceptance", [])
        raw_input = data.get("input", {})
        raw_control_dependencies = data.get("control_dependencies", [])
        raw_fallback_capabilities = data.get("fallback_capabilities", [])
        raw_capability_contract = data.get("capability_contract")
        raw_capability_manifest = data.get("capability_manifest")
        raw_implementation_manifests = data.get("implementation_manifests", [])
        if not isinstance(raw_dependencies, list) or not all(
            isinstance(item, str) for item in raw_dependencies
        ):
            raise ProgramError(f"step {step_id!r} depends_on must be a string list")
        if not isinstance(raw_control_dependencies, list) or not all(
            isinstance(item, str) for item in raw_control_dependencies
        ):
            raise ProgramError(f"step {step_id!r} control_dependencies must be a string list")
        if not isinstance(raw_fallback_capabilities, list) or not all(
            isinstance(item, str) and item for item in raw_fallback_capabilities
        ):
            raise ProgramError(f"step {step_id!r} fallback_capabilities must be a non-empty string list")
        if len(raw_fallback_capabilities) > 3:
            raise ProgramError(f"step {step_id!r} supports at most 3 fallback capabilities")
        if len(set(raw_fallback_capabilities)) != len(raw_fallback_capabilities):
            raise ProgramError(f"step {step_id!r} fallback_capabilities contains duplicates")
        if capability in raw_fallback_capabilities:
            raise ProgramError(f"step {step_id!r} fallback_capabilities repeats the primary capability")
        if len(set(raw_dependencies)) != len(raw_dependencies):
            raise ProgramError(f"step {step_id!r} depends_on contains duplicates")
        if len(set(raw_control_dependencies)) != len(raw_control_dependencies):
            raise ProgramError(f"step {step_id!r} control_dependencies contains duplicates")
        undeclared_controls = set(raw_control_dependencies) - set(raw_dependencies)
        if undeclared_controls:
            raise ProgramError(
                f"step {step_id!r} control dependencies must also appear in depends_on: "
                f"{sorted(undeclared_controls)}"
            )
        if not isinstance(raw_acceptance, list):
            raise ProgramError(f"step {step_id!r} acceptance must be a list")
        if not isinstance(raw_input, dict):
            raise ProgramError(f"step {step_id!r} input must be an object")
        if not isinstance(raw_implementation_manifests, list):
            raise ProgramError(f"step {step_id!r} implementation_manifests must be a list")

        try:
            capability_contract = (
                CapabilityContract.from_dict(raw_capability_contract)
                if raw_capability_contract is not None
                else None
            )
            capability_manifest = (
                CapabilityManifest.from_dict(raw_capability_manifest)
                if raw_capability_manifest is not None
                else None
            )
            implementation_manifests = tuple(
                ImplementationManifest.from_dict(item)
                for item in raw_implementation_manifests
            )
        except (ContractError, ManifestError, ImplementationManifestError) as exc:
            raise ProgramError(f"step {step_id!r} {exc}") from exc

        if capability_manifest is not None:
            if capability_contract is None:
                capability_contract = capability_manifest.contract
            elif capability_contract.fingerprint != capability_manifest.contract.fingerprint:
                raise ProgramError(
                    f"step {step_id!r} capability_contract does not match capability_manifest.contract"
                )

        implementation_ids = [item.implementation_id for item in implementation_manifests]
        if len(set(implementation_ids)) != len(implementation_ids):
            raise ProgramError(f"step {step_id!r} implementation_manifests contains duplicate implementation_id values")
        declared_implementations = {capability, *raw_fallback_capabilities}
        undeclared_implementations = set(implementation_ids) - declared_implementations
        if undeclared_implementations:
            raise ProgramError(
                f"step {step_id!r} implementation_manifests contains undeclared implementations: "
                f"{sorted(undeclared_implementations)}"
            )
        if implementation_manifests and capability_manifest is None:
            raise ProgramError(
                f"step {step_id!r} implementation_manifests require capability_manifest"
            )
        if capability_manifest is not None:
            for item in implementation_manifests:
                if item.capability_manifest_sha256 != capability_manifest.digest:
                    raise ProgramError(
                        f"step {step_id!r} implementation manifest {item.implementation_id!r} "
                        "is bound to a different capability manifest"
                    )

        return cls(
            id=step_id,
            capability=capability,
            fallback_capabilities=tuple(raw_fallback_capabilities),
            capability_contract=capability_contract,
            capability_manifest=capability_manifest,
            implementation_manifests=implementation_manifests,
            instruction=str(data.get("instruction", "")),
            input=raw_input,
            depends_on=tuple(raw_dependencies),
            control_dependencies=tuple(raw_control_dependencies),
            acceptance=tuple(AcceptanceRule.from_dict(rule) for rule in raw_acceptance),
            max_attempts=max_attempts,
        )

    def implementation_manifest_for(self, implementation_id: str) -> ImplementationManifest | None:
        for manifest in self.implementation_manifests:
            if manifest.implementation_id == implementation_id:
                return manifest
        return None

    @property
    def data_dependencies(self) -> tuple[str, ...]:
        controls = set(self.control_dependencies)
        return tuple(dependency for dependency in self.depends_on if dependency not in controls)


@dataclass(frozen=True)
class TaskProgram:
    version: str
    goal: str
    final_step: str
    steps: tuple[StepSpec, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskProgram":
        raw_steps = data.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise ProgramError("program requires at least one step")

        steps = tuple(StepSpec.from_dict(step) for step in raw_steps)
        identifiers = [step.id for step in steps]
        if len(set(identifiers)) != len(identifiers):
            raise ProgramError("step ids must be unique")

        known = set(identifiers)
        for step in steps:
            missing = set(step.depends_on) - known
            if missing:
                raise ProgramError(f"step {step.id!r} has missing dependencies: {sorted(missing)}")
            if step.id in step.depends_on:
                raise ProgramError(f"step {step.id!r} cannot depend on itself")

        final_step = data.get("final_step")
        if final_step not in known:
            raise ProgramError("final_step must reference a declared step")

        program = cls(
            version=str(data.get("version", "0.1")),
            goal=str(data.get("goal", "")),
            final_step=final_step,
            steps=steps,
        )
        program.execution_order()
        return program

    def execution_order(self) -> tuple[StepSpec, ...]:
        by_id = {step.id: step for step in self.steps}
        remaining = set(by_id)
        completed: set[str] = set()
        ordered: list[StepSpec] = []

        while remaining:
            ready = [
                by_id[step_id]
                for step_id in remaining
                if set(by_id[step_id].depends_on) <= completed
            ]
            if not ready:
                raise ProgramError("task graph contains a dependency cycle")
            ready.sort(key=lambda step: step.id)
            for step in ready:
                ordered.append(step)
                completed.add(step.id)
                remaining.remove(step.id)

        return tuple(ordered)
