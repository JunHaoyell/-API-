from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol

from .portable_capability import PortableCapabilityLease


class CapabilityISAError(ValueError):
    pass


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha(value: object) -> str:
    return hashlib.sha256(_canon(value)).hexdigest()


@dataclass(frozen=True)
class CapabilitySlot:
    name: str
    capability_id: str
    contract_digest: str
    semantic_profile_id: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CapabilitySlot":
        allowed = {"name", "capability_id", "contract_digest", "semantic_profile_id"}
        extra = set(data) - allowed
        if extra:
            raise CapabilityISAError(f"slot contains forbidden metadata fields: {sorted(extra)}")
        values = {k: data.get(k) for k in allowed}
        if not all(isinstance(values[k], str) and values[k] for k in allowed):
            raise CapabilityISAError("slot fields must be non-empty strings")
        return cls(**values)  # type: ignore[arg-type]

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "capability_id": self.capability_id,
            "contract_digest": self.contract_digest,
            "semantic_profile_id": self.semantic_profile_id,
        }


@dataclass(frozen=True)
class CapabilityInstruction:
    op: str
    args: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CapabilityInstruction":
        if set(data) - {"op", "args"}:
            raise CapabilityISAError("instruction has unknown top-level fields")
        op = data.get("op")
        args = data.get("args", {})
        if not isinstance(op, str) or not op:
            raise CapabilityISAError("instruction requires op")
        if not isinstance(args, Mapping):
            raise CapabilityISAError("instruction args must be an object")
        return cls(op=op, args=dict(args))

    def as_dict(self) -> dict[str, Any]:
        return {"op": self.op, "args": dict(self.args)}


@dataclass(frozen=True)
class CapabilityISAProgram:
    version: str
    slots: tuple[CapabilitySlot, ...]
    instructions: tuple[CapabilityInstruction, ...]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CapabilityISAProgram":
        allowed = {"version", "slots", "instructions"}
        extra = set(data) - allowed
        if extra:
            raise CapabilityISAError(f"program contains forbidden metadata fields: {sorted(extra)}")
        version = data.get("version", "vdnc-cap-isa/0.1")
        raw_slots = data.get("slots")
        raw_instructions = data.get("instructions")
        if not isinstance(version, str) or not version:
            raise CapabilityISAError("version must be a non-empty string")
        if not isinstance(raw_slots, list) or not raw_slots:
            raise CapabilityISAError("program requires at least one capability slot")
        if not isinstance(raw_instructions, list) or not raw_instructions:
            raise CapabilityISAError("program requires instructions")
        slots = tuple(CapabilitySlot.from_dict(x) for x in raw_slots)
        if len({s.name for s in slots}) != len(slots):
            raise CapabilityISAError("capability slot names must be unique")
        return cls(
            version=version,
            slots=slots,
            instructions=tuple(CapabilityInstruction.from_dict(x) for x in raw_instructions),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "slots": [s.as_dict() for s in self.slots],
            "instructions": [i.as_dict() for i in self.instructions],
        }

    @property
    def digest(self) -> str:
        return _sha(self.as_dict())


@dataclass(frozen=True)
class StaticVerificationResult:
    passed: bool
    reasons: tuple[str, ...]


class CapabilityISAStaticVerifier:
    ALLOWED_OPS = {"cap.bind", "cap.invoke", "cap.verify", "ret"}
    RESERVED_METADATA_KEYS = {
        "provider", "provider_id", "model", "model_id", "backend", "backend_id",
        "runtime", "runtime_id", "api_surface", "adapter", "adapter_id", "os",
        "platform", "opaque_handle", "endpoint", "url",
    }

    def __init__(self, *, max_instructions: int = 32):
        self.max_instructions = max_instructions

    @classmethod
    def _forbidden_metadata_paths(cls, value: Any, *, path: str = "") -> list[str]:
        """Inspect VM metadata only.

        User payload is intentionally opaque: a user may legitimately ask about Apple,
        Chrome, models, URLs, etc. Only control metadata is provider-blind.
        """
        bad: list[str] = []
        if isinstance(value, Mapping):
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                if str(key) in cls.RESERVED_METADATA_KEYS:
                    bad.append(child_path)
                # `payload` and `prompt` are user data, not VM control metadata.
                if str(key) in {"payload", "prompt"}:
                    continue
                bad.extend(cls._forbidden_metadata_paths(child, path=child_path))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                bad.extend(cls._forbidden_metadata_paths(child, path=f"{path}[{index}]"))
        return bad

    def verify(self, program: CapabilityISAProgram) -> StaticVerificationResult:
        reasons: list[str] = []
        if program.version != "vdnc-cap-isa/0.1":
            reasons.append("unsupported_isa_version")
        if len(program.instructions) > self.max_instructions:
            reasons.append("instruction_budget_exceeded")

        slots = {s.name: s for s in program.slots}
        bound: dict[str, str] = {}
        values: set[str] = set()
        verified: set[str] = set()
        returned = False

        for index, inst in enumerate(program.instructions):
            if inst.op not in self.ALLOWED_OPS:
                reasons.append(f"unknown_or_vendor_opcode:{index}:{inst.op}")
                continue
            forbidden = self._forbidden_metadata_paths(inst.args)
            if forbidden:
                reasons.append(f"provider_or_transport_metadata_forbidden:{index}:{','.join(sorted(forbidden))}")

            a = inst.args
            if inst.op == "cap.bind":
                if set(a) != {"slot", "dst"}:
                    reasons.append(f"invalid_bind_shape:{index}")
                    continue
                slot, dst = a.get("slot"), a.get("dst")
                if slot not in slots:
                    reasons.append(f"unknown_slot:{index}")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{index}")
                elif dst in values or dst in bound:
                    reasons.append(f"register_redefinition:{index}:{dst}")
                elif slot in slots:
                    bound[dst] = str(slot)
            elif inst.op == "cap.invoke":
                if set(a) != {"lease", "dst", "request"}:
                    reasons.append(f"invalid_invoke_shape:{index}")
                    continue
                lease, dst, request = a.get("lease"), a.get("dst"), a.get("request")
                if lease not in bound:
                    reasons.append(f"invoke_without_verified_binding:{index}")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{index}")
                elif dst in values or dst in bound:
                    reasons.append(f"register_redefinition:{index}:{dst}")
                else:
                    values.add(dst)
                if not isinstance(request, Mapping) or "payload" not in request:
                    reasons.append(f"invalid_invoke_request:{index}")
            elif inst.op == "cap.verify":
                if set(a) != {"src", "dst", "rules"}:
                    reasons.append(f"invalid_verify_shape:{index}")
                    continue
                src, dst, rules = a.get("src"), a.get("dst"), a.get("rules")
                if src not in values:
                    reasons.append(f"verify_unknown_value:{index}")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{index}")
                elif dst in values or dst in bound or dst in verified:
                    reasons.append(f"register_redefinition:{index}:{dst}")
                else:
                    verified.add(dst)
                if not isinstance(rules, list) or not rules:
                    reasons.append(f"verification_rules_required:{index}")
            elif inst.op == "ret":
                if set(a) != {"src"}:
                    reasons.append(f"invalid_ret_shape:{index}")
                    continue
                if returned:
                    reasons.append("multiple_returns")
                returned = True
                if a.get("src") not in verified:
                    reasons.append(f"return_requires_verified_value:{index}")
                if index != len(program.instructions) - 1:
                    reasons.append("return_must_be_final_instruction")

        if not returned:
            reasons.append("missing_return")
        return StaticVerificationResult(not reasons, tuple(reasons))


class CapabilityLeaseExecutor(Protocol):
    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        ...


@dataclass(frozen=True)
class CapabilityISAExecutionResult:
    output: Any
    program_digest: str
    verified: bool
    executed_invocations: int
    verification_digest: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "output": self.output,
            "program_digest": self.program_digest,
            "verified": self.verified,
            "executed_invocations": self.executed_invocations,
            "verification_digest": self.verification_digest,
        }


def _get_path(value: Any, path: str) -> Any:
    current = value
    for part in path.split(".") if path else []:
        if not isinstance(current, Mapping) or part not in current:
            raise KeyError(path)
        current = current[part]
    return current


def verify_value(value: Any, rules: list[Mapping[str, Any]]) -> tuple[bool, list[str]]:
    failures: list[str] = []
    for rule in rules:
        kind = rule.get("type")
        if kind == "non_empty":
            if value in (None, "", [], {}):
                failures.append("non_empty")
        elif kind == "json_object":
            if not isinstance(value, Mapping):
                failures.append("json_object")
        elif kind == "field_equals":
            try:
                actual = _get_path(value, str(rule.get("path", "")))
            except KeyError:
                failures.append("field_equals:missing")
            else:
                if actual != rule.get("value"):
                    failures.append("field_equals:mismatch")
        elif kind == "exact_keys":
            expected = set(rule.get("value", []))
            if not isinstance(value, Mapping) or set(value) != expected:
                failures.append("exact_keys")
        else:
            failures.append(f"unknown_rule:{kind}")
    return not failures, failures


class CapabilityISAVM:
    def __init__(self, executor: CapabilityLeaseExecutor, verifier: CapabilityISAStaticVerifier | None = None):
        self.executor = executor
        self.verifier = verifier or CapabilityISAStaticVerifier()

    def run(
        self,
        program: CapabilityISAProgram,
        leases: Mapping[str, PortableCapabilityLease],
    ) -> CapabilityISAExecutionResult:
        static = self.verifier.verify(program)
        if not static.passed:
            raise CapabilityISAError("static_verification_failed:" + "|".join(static.reasons))

        slots = {s.name: s for s in program.slots}
        registers: dict[str, Any] = {}
        bound: dict[str, PortableCapabilityLease] = {}
        invocations = 0
        last_verification: dict[str, Any] | None = None

        for inst in program.instructions:
            a = inst.args
            if inst.op == "cap.bind":
                slot_name = str(a["slot"])
                slot = slots[slot_name]
                lease = leases.get(slot_name)
                if lease is None:
                    raise CapabilityISAError(f"missing_external_lease:{slot_name}")
                if lease.capability_id != slot.capability_id:
                    raise CapabilityISAError("lease_capability_mismatch")
                if lease.contract_digest != slot.contract_digest:
                    raise CapabilityISAError("lease_contract_digest_mismatch")
                if lease.semantic_profile_id != slot.semantic_profile_id:
                    raise CapabilityISAError("lease_semantic_profile_mismatch")
                bound[str(a["dst"])] = lease
            elif inst.op == "cap.invoke":
                lease = bound[str(a["lease"])]
                invocations += 1
                registers[str(a["dst"])] = self.executor.invoke(lease, a["request"])
            elif inst.op == "cap.verify":
                value = registers[str(a["src"])]
                ok, failures = verify_value(value, list(a["rules"]))
                last_verification = {"passed": ok, "failures": failures, "value_digest": _sha(value)}
                if not ok:
                    raise CapabilityISAError("runtime_verification_failed:" + ",".join(failures))
                registers[str(a["dst"])] = value
            elif inst.op == "ret":
                value = registers[str(a["src"])]
                if last_verification is None or not last_verification["passed"]:
                    raise CapabilityISAError("return_without_runtime_verification")
                return CapabilityISAExecutionResult(
                    output=value,
                    program_digest=program.digest,
                    verified=True,
                    executed_invocations=invocations,
                    verification_digest=_sha(last_verification),
                )
        raise CapabilityISAError("program_did_not_return")


class InMemoryCapabilityHost:
    """Deterministic host used by Experiment 051.

    Provider identity stays in this host-internal table. Public execution results never
    contain it. The callable receives only the generic request object.
    """
    def __init__(self):
        self._handlers: dict[str, Callable[[Mapping[str, Any]], Any]] = {}
        self._internal_provider: dict[str, str] = {}
        self.invocations = 0

    def register(self, lease: PortableCapabilityLease, *, provider_id: str, handler: Callable[[Mapping[str, Any]], Any]) -> None:
        self._handlers[lease.opaque_handle] = handler
        self._internal_provider[lease.opaque_handle] = provider_id

    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        if lease.opaque_handle not in self._handlers:
            raise CapabilityISAError("unknown_opaque_lease_handle")
        self.invocations += 1
        return self._handlers[lease.opaque_handle](request)

    def internal_provider_for(self, lease: PortableCapabilityLease) -> str:
        return self._internal_provider[lease.opaque_handle]
