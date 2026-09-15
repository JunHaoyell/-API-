from __future__ import annotations

import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol

from .portable_capability import PortableCapabilityLease


class CapabilityDataflowError(ValueError):
    pass


class CapabilityDataflowExecutionError(CapabilityDataflowError):
    """Runtime failure carrying provider-blind, value-free partial evidence."""

    def __init__(
        self,
        message: str,
        *,
        program_digest: str,
        failed_instruction: int,
        executed_invocations: int,
        partial_execution_graph_digest: str,
        verification_chain_digest: str,
        verified_register_digests: Mapping[str, str],
        failed_raw_register: str | None = None,
    ):
        super().__init__(message)
        self.program_digest = program_digest
        self.failed_instruction = failed_instruction
        self.executed_invocations = executed_invocations
        self.partial_execution_graph_digest = partial_execution_graph_digest
        self.verification_chain_digest = verification_chain_digest
        self.verified_register_digests = dict(sorted(verified_register_digests.items()))
        self.failed_raw_register = failed_raw_register

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": "failed",
            "reason": str(self),
            "program_digest": self.program_digest,
            "failed_instruction": self.failed_instruction,
            "executed_invocations": self.executed_invocations,
            "partial_execution_graph_digest": self.partial_execution_graph_digest,
            "verification_chain_digest": self.verification_chain_digest,
            "verified_register_digests": self.verified_register_digests,
        }
        if self.failed_raw_register is not None:
            result["failed_raw_register"] = self.failed_raw_register
        return result


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha(value: object) -> str:
    return hashlib.sha256(_canon(value)).hexdigest()


@dataclass(frozen=True)
class DataflowCapabilitySlot:
    name: str
    capability_id: str
    contract_digest: str
    semantic_profile_id: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DataflowCapabilitySlot":
        allowed = {"name", "capability_id", "contract_digest", "semantic_profile_id"}
        extra = set(data) - allowed
        if extra:
            raise CapabilityDataflowError(f"slot contains forbidden metadata fields: {sorted(extra)}")
        vals = {k: data.get(k) for k in allowed}
        if not all(isinstance(vals[k], str) and vals[k] for k in allowed):
            raise CapabilityDataflowError("slot fields must be non-empty strings")
        return cls(**vals)  # type: ignore[arg-type]

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "capability_id": self.capability_id,
            "contract_digest": self.contract_digest,
            "semantic_profile_id": self.semantic_profile_id,
        }


@dataclass(frozen=True)
class DataflowInstruction:
    op: str
    args: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DataflowInstruction":
        if set(data) - {"op", "args"}:
            raise CapabilityDataflowError("instruction has unknown top-level fields")
        op = data.get("op")
        args = data.get("args", {})
        if not isinstance(op, str) or not op:
            raise CapabilityDataflowError("instruction requires op")
        if not isinstance(args, Mapping):
            raise CapabilityDataflowError("instruction args must be an object")
        return cls(op=op, args=dict(args))

    def as_dict(self) -> dict[str, Any]:
        return {"op": self.op, "args": dict(self.args)}


@dataclass(frozen=True)
class CapabilityDataflowProgram:
    version: str
    slots: tuple[DataflowCapabilitySlot, ...]
    instructions: tuple[DataflowInstruction, ...]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CapabilityDataflowProgram":
        allowed = {"version", "slots", "instructions"}
        extra = set(data) - allowed
        if extra:
            raise CapabilityDataflowError(f"program contains forbidden metadata fields: {sorted(extra)}")
        version = data.get("version")
        slots = data.get("slots")
        instructions = data.get("instructions")
        if not isinstance(version, str) or not version:
            raise CapabilityDataflowError("version must be a non-empty string")
        if not isinstance(slots, list) or not slots:
            raise CapabilityDataflowError("program requires capability slots")
        if not isinstance(instructions, list) or not instructions:
            raise CapabilityDataflowError("program requires instructions")
        parsed_slots = tuple(DataflowCapabilitySlot.from_dict(x) for x in slots)
        if len({s.name for s in parsed_slots}) != len(parsed_slots):
            raise CapabilityDataflowError("capability slot names must be unique")
        return cls(
            version=version,
            slots=parsed_slots,
            instructions=tuple(DataflowInstruction.from_dict(x) for x in instructions),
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
class DataflowStaticResult:
    passed: bool
    reasons: tuple[str, ...]


class CapabilityDataflowStaticVerifier:
    """Static information-flow verifier for Capability ISA v0.2-v0.6.

    Neural outputs are RAW until cap.verify. A downstream cap.invoke may reference only
    VERIFIED registers. This is the key Experiment 052 boundary: semantic verification
    is an information-flow gate, not merely a pre-return check.
    """

    ALLOWED_OPS = {
        "cap.bind", "cap.invoke", "cap.invoke.consensus", "cap.verify",
        "cap.join", "cap.parallel", "cap.parallel.deadline", "ret",
    }
    SUPPORTED_VERSIONS = {
        "vdnc-cap-isa/0.2", "vdnc-cap-isa/0.3", "vdnc-cap-isa/0.4",
        "vdnc-cap-isa/0.5", "vdnc-cap-isa/0.6",
    }
    RESERVED_METADATA_KEYS = {
        "provider", "provider_id", "model", "model_id", "backend", "backend_id",
        "runtime", "runtime_id", "api_surface", "adapter", "adapter_id", "os",
        "platform", "opaque_handle", "endpoint", "url",
    }

    def __init__(self, *, max_instructions: int = 64):
        self.max_instructions = max_instructions

    @classmethod
    def _forbidden_metadata_paths(cls, value: Any, path: str = "") -> list[str]:
        bad: list[str] = []
        if isinstance(value, Mapping):
            # A ref object is VM control metadata and is inspected normally.
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                if str(key) in cls.RESERVED_METADATA_KEYS:
                    bad.append(child_path)
                if str(key) in {"prompt"}:
                    continue
                bad.extend(cls._forbidden_metadata_paths(child, child_path))
        elif isinstance(value, list):
            for i, child in enumerate(value):
                bad.extend(cls._forbidden_metadata_paths(child, f"{path}[{i}]"))
        return bad

    @staticmethod
    def _collect_refs(value: Any, path: str = "") -> list[tuple[str, str, str]]:
        """Return (register, value_path, location) tuples."""
        refs: list[tuple[str, str, str]] = []
        if isinstance(value, Mapping):
            if "$ref" in value:
                if set(value) - {"$ref", "path"}:
                    refs.append(("__malformed__", "", path or "$"))
                    return refs
                reg = value.get("$ref")
                p = value.get("path", "")
                if not isinstance(reg, str) or not reg.startswith("%") or not isinstance(p, str):
                    refs.append(("__malformed__", "", path or "$"))
                else:
                    refs.append((reg, p, path or "$"))
                return refs
            for key, child in value.items():
                refs.extend(CapabilityDataflowStaticVerifier._collect_refs(child, f"{path}.{key}" if path else str(key)))
        elif isinstance(value, list):
            for i, child in enumerate(value):
                refs.extend(CapabilityDataflowStaticVerifier._collect_refs(child, f"{path}[{i}]"))
        return refs

    def verify(self, program: CapabilityDataflowProgram) -> DataflowStaticResult:
        reasons: list[str] = []
        if program.version not in self.SUPPORTED_VERSIONS:
            reasons.append("unsupported_isa_version")
        if len(program.instructions) > self.max_instructions:
            reasons.append("instruction_budget_exceeded")

        slots = {s.name: s for s in program.slots}
        state: dict[str, str] = {}  # lease/raw/verified
        returned = False

        def check_verified_refs(value: Any, idx: int, context: str) -> None:
            for reg, _p, loc in self._collect_refs(value):
                if reg == "__malformed__":
                    reasons.append(f"malformed_dataflow_ref:{idx}:{context}:{loc}")
                    continue
                kind = state.get(reg)
                if kind is None:
                    reasons.append(f"unknown_or_forward_dataflow_ref:{idx}:{reg}")
                elif kind != "verified":
                    reasons.append(f"unverified_dataflow_forbidden:{idx}:{reg}:{kind}")

        for idx, inst in enumerate(program.instructions):
            if inst.op not in self.ALLOWED_OPS:
                reasons.append(f"unknown_or_vendor_opcode:{idx}:{inst.op}")
                continue
            if inst.op == "cap.join" and program.version != "vdnc-cap-isa/0.3":
                if program.version not in {"vdnc-cap-isa/0.3", "vdnc-cap-isa/0.4", "vdnc-cap-isa/0.5", "vdnc-cap-isa/0.6"}:
                    reasons.append(f"opcode_requires_v0.3:{idx}:cap.join")
            if inst.op == "cap.parallel" and program.version != "vdnc-cap-isa/0.4":
                if program.version not in {"vdnc-cap-isa/0.4", "vdnc-cap-isa/0.5", "vdnc-cap-isa/0.6"}:
                    reasons.append(f"opcode_requires_v0.4:{idx}:cap.parallel")
            if inst.op == "cap.parallel.deadline" and program.version not in {"vdnc-cap-isa/0.5", "vdnc-cap-isa/0.6"}:
                reasons.append(f"opcode_requires_v0.5:{idx}:cap.parallel.deadline")
            if inst.op == "cap.invoke.consensus" and program.version != "vdnc-cap-isa/0.6":
                reasons.append(f"opcode_requires_v0.6:{idx}:cap.invoke.consensus")
            forbidden = self._forbidden_metadata_paths(inst.args)
            if forbidden:
                reasons.append(f"provider_or_transport_metadata_forbidden:{idx}:{','.join(sorted(forbidden))}")

            a = inst.args
            if inst.op == "cap.bind":
                if set(a) != {"slot", "dst"}:
                    reasons.append(f"invalid_bind_shape:{idx}")
                    continue
                slot, dst = a.get("slot"), a.get("dst")
                if slot not in slots:
                    reasons.append(f"unknown_slot:{idx}")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{idx}")
                elif dst in state:
                    reasons.append(f"register_redefinition:{idx}:{dst}")
                elif slot in slots:
                    state[dst] = "lease"

            elif inst.op == "cap.invoke":
                if set(a) != {"lease", "dst", "request"}:
                    reasons.append(f"invalid_invoke_shape:{idx}")
                    continue
                lease, dst, request = a.get("lease"), a.get("dst"), a.get("request")
                if state.get(str(lease)) != "lease":
                    reasons.append(f"invoke_without_verified_binding:{idx}")
                if not isinstance(request, Mapping) or "payload" not in request:
                    reasons.append(f"invalid_invoke_request:{idx}")
                else:
                    check_verified_refs(request, idx, "request")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{idx}")
                elif dst in state:
                    reasons.append(f"register_redefinition:{idx}:{dst}")
                else:
                    state[dst] = "raw"

            elif inst.op == "cap.invoke.consensus":
                required = {"lease", "dst", "request", "min_witnesses", "min_route_classes"}
                if set(a) != required:
                    reasons.append(f"invalid_consensus_invoke_shape:{idx}")
                    continue
                lease, dst, request = a.get("lease"), a.get("dst"), a.get("request")
                min_witnesses = a.get("min_witnesses")
                min_route_classes = a.get("min_route_classes")
                if state.get(str(lease)) != "lease":
                    reasons.append(f"consensus_invoke_without_verified_binding:{idx}")
                if not isinstance(request, Mapping) or "payload" not in request:
                    reasons.append(f"invalid_consensus_invoke_request:{idx}")
                else:
                    check_verified_refs(request, idx, "consensus_request")
                if (
                    isinstance(min_witnesses, bool)
                    or not isinstance(min_witnesses, int)
                    or not 2 <= min_witnesses <= 8
                ):
                    reasons.append(f"consensus_witness_count_invalid:{idx}")
                if (
                    isinstance(min_route_classes, bool)
                    or not isinstance(min_route_classes, int)
                    or not 2 <= min_route_classes <= 8
                    or (isinstance(min_witnesses, int) and not isinstance(min_witnesses, bool) and min_route_classes > min_witnesses)
                ):
                    reasons.append(f"consensus_route_class_count_invalid:{idx}")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{idx}")
                elif dst in state:
                    reasons.append(f"register_redefinition:{idx}:{dst}")
                else:
                    state[dst] = "raw"

            elif inst.op == "cap.verify":
                if set(a) != {"src", "dst", "rules"}:
                    reasons.append(f"invalid_verify_shape:{idx}")
                    continue
                src, dst, rules = a.get("src"), a.get("dst"), a.get("rules")
                if state.get(str(src)) != "raw":
                    reasons.append(f"verify_requires_raw_value:{idx}")
                if not isinstance(rules, list) or not rules:
                    reasons.append(f"verification_rules_required:{idx}")
                else:
                    # Relational verification may compare against prior VERIFIED values.
                    check_verified_refs(rules, idx, "rules")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{idx}")
                elif dst in state:
                    reasons.append(f"register_redefinition:{idx}:{dst}")
                else:
                    state[dst] = "verified"

            elif inst.op == "cap.join":
                if set(a) != {"inputs", "dst"}:
                    reasons.append(f"invalid_join_shape:{idx}")
                    continue
                inputs, dst = a.get("inputs"), a.get("dst")
                if not isinstance(inputs, Mapping) or not inputs:
                    reasons.append(f"join_inputs_required:{idx}")
                elif len(inputs) > 8:
                    reasons.append(f"join_input_budget_exceeded:{idx}")
                else:
                    source_registers: list[str] = []
                    for name, ref in inputs.items():
                        if not isinstance(name, str) or not name:
                            reasons.append(f"invalid_join_input_name:{idx}")
                        if not isinstance(ref, Mapping) or "$ref" not in ref or set(ref) - {"$ref", "path"}:
                            reasons.append(f"join_requires_direct_ref:{idx}:{name}")
                            continue
                        collected = self._collect_refs(ref)
                        if len(collected) != 1 or collected[0][0] == "__malformed__":
                            reasons.append(f"join_requires_direct_ref:{idx}:{name}")
                            continue
                        reg = collected[0][0]
                        source_registers.append(reg)
                        kind = state.get(reg)
                        if kind is None:
                            reasons.append(f"unknown_or_forward_dataflow_ref:{idx}:{reg}")
                        elif kind != "verified":
                            reasons.append(f"unverified_dataflow_forbidden:{idx}:{reg}:{kind}")
                    if len(source_registers) != len(set(source_registers)):
                        reasons.append(f"duplicate_join_source_register:{idx}")
                if not isinstance(dst, str) or not dst.startswith("%"):
                    reasons.append(f"invalid_register:{idx}")
                elif dst in state:
                    reasons.append(f"register_redefinition:{idx}:{dst}")
                else:
                    state[dst] = "verified"

            elif inst.op in {"cap.parallel", "cap.parallel.deadline"}:
                expected_shape = {"branches", "deadline_ms"} if inst.op == "cap.parallel.deadline" else {"branches"}
                if set(a) != expected_shape:
                    reasons.append(f"invalid_parallel_shape:{idx}")
                    continue
                if inst.op == "cap.parallel.deadline":
                    deadline_ms = a.get("deadline_ms")
                    if isinstance(deadline_ms, bool) or not isinstance(deadline_ms, int) or not 1 <= deadline_ms <= 600_000:
                        reasons.append(f"parallel_deadline_invalid:{idx}")
                branches = a.get("branches")
                if not isinstance(branches, list) or not 2 <= len(branches) <= 8:
                    reasons.append(f"parallel_branch_count_invalid:{idx}")
                    continue
                names: list[str] = []
                destinations: list[str] = []
                parsed_destinations: list[tuple[str, str]] = []
                for branch_index, branch in enumerate(branches):
                    prefix = f"{idx}:{branch_index}"
                    required = {"name", "lease", "dst", "request", "rules", "verified_dst"}
                    if not isinstance(branch, Mapping) or set(branch) != required:
                        reasons.append(f"invalid_parallel_branch_shape:{prefix}")
                        continue
                    name = branch.get("name")
                    lease = branch.get("lease")
                    dst = branch.get("dst")
                    request = branch.get("request")
                    rules = branch.get("rules")
                    verified_dst = branch.get("verified_dst")
                    if not isinstance(name, str) or not name:
                        reasons.append(f"invalid_parallel_branch_name:{prefix}")
                    else:
                        names.append(name)
                    if state.get(str(lease)) != "lease":
                        reasons.append(f"parallel_without_verified_binding:{prefix}")
                    if not isinstance(request, Mapping) or "payload" not in request:
                        reasons.append(f"invalid_parallel_request:{prefix}")
                    else:
                        check_verified_refs(request, idx, f"parallel_request:{branch_index}")
                    if not isinstance(rules, list) or not rules:
                        reasons.append(f"parallel_verification_rules_required:{prefix}")
                    else:
                        check_verified_refs(rules, idx, f"parallel_rules:{branch_index}")
                    valid_dsts = True
                    for label, reg in (("dst", dst), ("verified_dst", verified_dst)):
                        if not isinstance(reg, str) or not reg.startswith("%"):
                            reasons.append(f"invalid_parallel_{label}:{prefix}")
                            valid_dsts = False
                        else:
                            destinations.append(reg)
                            if reg in state:
                                reasons.append(f"register_redefinition:{idx}:{reg}")
                    if valid_dsts:
                        parsed_destinations.append((str(dst), str(verified_dst)))
                if len(names) != len(set(names)):
                    reasons.append(f"duplicate_parallel_branch_name:{idx}")
                if len(destinations) != len(set(destinations)):
                    reasons.append(f"duplicate_parallel_destination:{idx}")
                if len(destinations) == len(set(destinations)):
                    for raw_dst, verified_dst in parsed_destinations:
                        if raw_dst not in state and verified_dst not in state:
                            state[raw_dst] = "raw"
                            state[verified_dst] = "verified"

            elif inst.op == "ret":
                if set(a) != {"src"}:
                    reasons.append(f"invalid_ret_shape:{idx}")
                    continue
                if returned:
                    reasons.append("multiple_returns")
                returned = True
                src = a.get("src")
                if state.get(str(src)) != "verified":
                    reasons.append(f"return_requires_verified_value:{idx}")
                if idx != len(program.instructions) - 1:
                    reasons.append("return_must_be_final_instruction")

        if not returned:
            reasons.append("missing_return")
        return DataflowStaticResult(not reasons, tuple(reasons))


class DataflowLeaseExecutor(Protocol):
    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        ...


class DataflowLeaseResolver(Protocol):
    """Trusted host-side resolver used by ``cap.bind``.

    Application bytecode supplies only a capability slot. Provider, model,
    backend, acquisition and cache selection remain outside the program.
    """

    def resolve(self, slot: DataflowCapabilitySlot) -> PortableCapabilityLease | None:
        ...


def _get_path(value: Any, path: str) -> Any:
    cur = value
    if not path:
        return cur
    for part in path.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            raise KeyError(path)
        cur = cur[part]
    return cur


def _resolve_refs(value: Any, verified_registers: Mapping[str, Any]) -> Any:
    if isinstance(value, Mapping):
        if "$ref" in value:
            if set(value) - {"$ref", "path"}:
                raise CapabilityDataflowError("malformed_dataflow_ref")
            reg = value.get("$ref")
            path = value.get("path", "")
            if reg not in verified_registers:
                raise CapabilityDataflowError("runtime_unverified_dataflow_ref")
            try:
                return _get_path(verified_registers[str(reg)], str(path))
            except KeyError as exc:
                raise CapabilityDataflowError("runtime_dataflow_path_missing") from exc
        return {k: _resolve_refs(v, verified_registers) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_refs(v, verified_registers) for v in value]
    return value


def _verify_rules(value: Any, rules: list[Mapping[str, Any]], verified_registers: Mapping[str, Any]) -> tuple[bool, list[str]]:
    failures: list[str] = []
    for rule in rules:
        kind = rule.get("type")
        if kind == "equals":
            if _canon(value) != _canon(rule.get("value")):
                failures.append("equals:mismatch")
        elif kind == "one_of":
            allowed = rule.get("value")
            if not isinstance(allowed, list) or not allowed or not any(
                _canon(value) == _canon(candidate) for candidate in allowed
            ):
                failures.append("one_of:mismatch")
        elif kind in {"equals_ref", "not_equals_ref"}:
            try:
                expected = _resolve_refs(rule.get("expected"), verified_registers)
            except CapabilityDataflowError:
                failures.append(f"{kind}:missing")
            else:
                equal = _canon(value) == _canon(expected)
                if (kind == "equals_ref" and not equal) or (kind == "not_equals_ref" and equal):
                    failures.append(f"{kind}:mismatch")
        elif kind == "json_object":
            if not isinstance(value, Mapping):
                failures.append("json_object")
        elif kind == "non_empty":
            if value in (None, "", [], {}):
                failures.append("non_empty")
        elif kind == "exact_keys":
            expected = set(rule.get("value", []))
            if not isinstance(value, Mapping) or set(value) != expected:
                failures.append("exact_keys")
        elif kind == "field_equals":
            try:
                actual = _get_path(value, str(rule.get("path", "")))
            except KeyError:
                failures.append("field_equals:missing")
            else:
                if actual != rule.get("value"):
                    failures.append("field_equals:mismatch")
        elif kind == "field_equals_ref":
            try:
                actual = _get_path(value, str(rule.get("path", "")))
                expected = _resolve_refs(rule.get("expected"), verified_registers)
            except (KeyError, CapabilityDataflowError):
                failures.append("field_equals_ref:missing")
            else:
                if actual != expected:
                    failures.append("field_equals_ref:mismatch")
        elif kind == "field_sum_refs":
            refs = rule.get("refs")
            try:
                actual = _get_path(value, str(rule.get("path", "")))
                if not isinstance(refs, list) or not refs:
                    raise CapabilityDataflowError("field_sum_refs:invalid_refs")
                terms = [_resolve_refs(ref, verified_registers) for ref in refs]
                if (
                    isinstance(actual, bool)
                    or not isinstance(actual, (int, float))
                    or any(isinstance(term, bool) or not isinstance(term, (int, float)) for term in terms)
                ):
                    raise CapabilityDataflowError("field_sum_refs:not_numeric")
                expected = sum(terms)
            except (KeyError, CapabilityDataflowError):
                failures.append("field_sum_refs:missing_or_invalid")
            else:
                if actual != expected:
                    failures.append("field_sum_refs:mismatch")
        else:
            failures.append(f"unknown_rule:{kind}")
    return not failures, failures


@dataclass(frozen=True)
class CapabilityDataflowExecutionResult:
    output: Any
    program_digest: str
    verified: bool
    executed_invocations: int
    execution_graph_digest: str
    verification_chain_digest: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "output": self.output,
            "program_digest": self.program_digest,
            "verified": self.verified,
            "executed_invocations": self.executed_invocations,
            "execution_graph_digest": self.execution_graph_digest,
            "verification_chain_digest": self.verification_chain_digest,
        }


class CapabilityDataflowVM:
    def __init__(
        self,
        executor: DataflowLeaseExecutor,
        verifier: CapabilityDataflowStaticVerifier | None = None,
        *,
        lease_resolver: DataflowLeaseResolver | None = None,
    ):
        self.executor = executor
        self.verifier = verifier or CapabilityDataflowStaticVerifier()
        self.lease_resolver = lease_resolver

    def run(
        self,
        program: CapabilityDataflowProgram,
        leases: Mapping[str, PortableCapabilityLease] | None = None,
    ) -> CapabilityDataflowExecutionResult:
        static = self.verifier.verify(program)
        if not static.passed:
            raise CapabilityDataflowError("static_verification_failed:" + "|".join(static.reasons))

        supplied_leases = leases or {}

        slots = {s.name: s for s in program.slots}
        bound: dict[str, PortableCapabilityLease] = {}
        raw: dict[str, Any] = {}
        verified: dict[str, Any] = {}
        graph_nodes: list[dict[str, Any]] = []
        verification_nodes: list[dict[str, Any]] = []
        invocations = 0

        def execution_failure(message: str, idx: int, failed_raw_register: str | None = None) -> CapabilityDataflowExecutionError:
            return CapabilityDataflowExecutionError(
                message,
                program_digest=program.digest,
                failed_instruction=idx,
                executed_invocations=invocations,
                partial_execution_graph_digest=_sha({"program": program.digest, "nodes": graph_nodes}),
                verification_chain_digest=_sha(verification_nodes),
                verified_register_digests={reg: _sha(value) for reg, value in verified.items()},
                failed_raw_register=failed_raw_register,
            )

        for idx, inst in enumerate(program.instructions):
            a = inst.args
            if inst.op == "cap.bind":
                slot_name = str(a["slot"])
                slot = slots[slot_name]
                lease = supplied_leases.get(slot_name)
                if lease is None and self.lease_resolver is not None:
                    lease = self.lease_resolver.resolve(slot)
                if lease is None:
                    reason = "capability_bind_unresolved" if self.lease_resolver is not None else "missing_external_lease"
                    raise CapabilityDataflowError(f"{reason}:{slot_name}")
                if lease.capability_id != slot.capability_id:
                    raise CapabilityDataflowError("lease_capability_mismatch")
                if lease.contract_digest != slot.contract_digest:
                    raise CapabilityDataflowError("lease_contract_digest_mismatch")
                if lease.semantic_profile_id != slot.semantic_profile_id:
                    raise CapabilityDataflowError("lease_semantic_profile_mismatch")
                bound[str(a["dst"])] = lease
                graph_nodes.append({"op": "cap.bind", "slot": slot.as_dict()})

            elif inst.op == "cap.invoke":
                lease = bound[str(a["lease"])]
                request = _resolve_refs(a["request"], verified)
                invocations += 1
                output = self.executor.invoke(lease, request)
                dst = str(a["dst"])
                raw[dst] = output
                refs = CapabilityDataflowStaticVerifier._collect_refs(a["request"])
                graph_nodes.append({
                    "op": "cap.invoke",
                    "instruction": idx,
                    "request_digest": _sha(request),
                    "input_value_digests": [
                        _sha(_get_path(verified[reg], path)) for reg, path, _loc in refs if reg in verified
                    ],
                    "output_digest": _sha(output),
                })

            elif inst.op == "cap.invoke.consensus":
                lease = bound[str(a["lease"])]
                request = _resolve_refs(a["request"], verified)
                invoke_consensus = getattr(self.executor, "invoke_consensus", None)
                if not callable(invoke_consensus):
                    raise execution_failure("runtime_consensus_executor_unavailable", idx)
                fence_token = secrets.token_hex(16)
                try:
                    outcome = invoke_consensus(
                        lease,
                        request,
                        int(a["min_witnesses"]),
                        int(a["min_route_classes"]),
                        fence_token,
                    )
                except Exception as exc:
                    attempted = getattr(exc, "attempted_witnesses", 0)
                    if isinstance(attempted, int) and not isinstance(attempted, bool) and attempted >= 0:
                        invocations += attempted
                    status = str(getattr(exc, "status", type(exc).__name__))
                    raise execution_failure("runtime_consensus_failed:" + status, idx) from exc
                required = {
                    "fence_token", "output", "witness_count", "route_class_count",
                    "attempted_witnesses", "agreement_digest",
                }
                if not isinstance(outcome, Mapping) or set(outcome) != required:
                    raise execution_failure("runtime_consensus_outcome_invalid", idx)
                witness_count = outcome.get("witness_count")
                route_class_count = outcome.get("route_class_count")
                attempted = outcome.get("attempted_witnesses")
                valid_counts = all(
                    isinstance(value, int) and not isinstance(value, bool)
                    for value in (witness_count, route_class_count, attempted)
                )
                if (
                    outcome.get("fence_token") != fence_token
                    or not valid_counts
                    or not 2 <= witness_count <= 8
                    or not 2 <= route_class_count <= witness_count
                    or witness_count < int(a["min_witnesses"])
                    or route_class_count < int(a["min_route_classes"])
                    or not witness_count <= attempted <= 8
                ):
                    raise execution_failure("runtime_consensus_outcome_invalid", idx)
                output = outcome["output"]
                expected_agreement = _sha({
                    "request_digest": _sha(request),
                    "output_digest": _sha(output),
                    "witness_count": witness_count,
                    "route_class_count": route_class_count,
                })
                if outcome.get("agreement_digest") != expected_agreement:
                    raise execution_failure("runtime_consensus_agreement_digest_mismatch", idx)
                invocations += attempted
                dst = str(a["dst"])
                raw[dst] = output
                refs = CapabilityDataflowStaticVerifier._collect_refs(a["request"])
                graph_nodes.append({
                    "op": "cap.invoke.consensus",
                    "instruction": idx,
                    "request_digest": _sha(request),
                    "input_value_digests": [
                        _sha(_get_path(verified[reg], path)) for reg, path, _loc in refs if reg in verified
                    ],
                    "output_digest": _sha(output),
                    "witness_count": witness_count,
                    "route_class_count": route_class_count,
                    "attempted_witnesses": attempted,
                    "agreement_digest": expected_agreement,
                })

            elif inst.op == "cap.verify":
                src = str(a["src"])
                value = raw[src]
                ok, failures = _verify_rules(value, list(a["rules"]), verified)
                node = {
                    "op": "cap.verify",
                    "instruction": idx,
                    "source_digest": _sha(value),
                    "rules_digest": _sha(a["rules"]),
                    "passed": ok,
                    "failures": failures,
                }
                verification_nodes.append(node)
                graph_nodes.append(node)
                if not ok:
                    raise execution_failure(
                        "runtime_verification_failed:" + ",".join(failures),
                        idx,
                        failed_raw_register=src,
                    )
                verified[str(a["dst"])] = value

            elif inst.op == "cap.join":
                inputs = dict(a["inputs"])
                value = {name: _resolve_refs(ref, verified) for name, ref in inputs.items()}
                dst = str(a["dst"])
                verified[dst] = value
                graph_nodes.append({
                    "op": "cap.join",
                    "instruction": idx,
                    "input_value_digests": {name: _sha(value[name]) for name in sorted(value)},
                    "output_digest": _sha(value),
                })

            elif inst.op in {"cap.parallel", "cap.parallel.deadline"}:
                branches = list(a["branches"])
                prepared: list[tuple[Mapping[str, Any], PortableCapabilityLease, Any]] = []
                for branch in branches:
                    prepared.append((branch, bound[str(branch["lease"])], _resolve_refs(branch["request"], verified)))
                invocations += len(prepared)
                outputs: dict[str, Any] = {}
                errors: dict[str, str] = {}
                deadline_ms = int(a["deadline_ms"]) if inst.op == "cap.parallel.deadline" else None
                invoke_many_deadline = getattr(self.executor, "invoke_many_deadline", None)
                invoke_many = getattr(self.executor, "invoke_many", None)
                timed_out: set[str] = set()
                if deadline_ms is not None and callable(invoke_many_deadline):
                    fence_token = secrets.token_hex(16)
                    try:
                        outcome = invoke_many_deadline(
                            [{"name": str(branch["name"]), "lease": lease, "request": request} for branch, lease, request in prepared],
                            deadline_ms,
                            fence_token,
                        )
                        if not isinstance(outcome, Mapping) or outcome.get("fence_token") != fence_token:
                            raise CapabilityDataflowError("parallel_deadline_fence_mismatch")
                        declared_names = {str(branch["name"]) for branch, _lease, _request in prepared}
                        batch_outputs = dict(outcome.get("outputs", {}))
                        batch_errors = {str(k): str(v) for k, v in dict(outcome.get("errors", {})).items()}
                        batch_timed_out = {str(name) for name in outcome.get("timed_out", [])}
                        if (
                            not set(batch_outputs) <= declared_names
                            or not set(batch_errors) <= declared_names
                            or not batch_timed_out <= declared_names
                            or set(batch_outputs) & batch_timed_out
                        ):
                            raise CapabilityDataflowError("parallel_deadline_outcome_invalid")
                        outputs.update(batch_outputs)
                        errors.update(batch_errors)
                        timed_out.update(batch_timed_out)
                    except Exception as exc:
                        errors["batch"] = type(exc).__name__
                elif deadline_ms is not None:
                    pool = ThreadPoolExecutor(max_workers=len(prepared), thread_name_prefix="vdnc-cap-deadline")
                    futures = {
                        pool.submit(self.executor.invoke, lease, request): str(branch["name"])
                        for branch, lease, request in prepared
                    }
                    done, pending = wait(futures, timeout=deadline_ms / 1000.0)
                    for future in done:
                        name = futures[future]
                        try:
                            outputs[name] = future.result()
                        except Exception as exc:
                            errors[name] = type(exc).__name__
                    for future in pending:
                        name = futures[future]
                        timed_out.add(name)
                        future.cancel()
                    pool.shutdown(wait=False, cancel_futures=True)
                elif callable(invoke_many):
                    try:
                        batch_outputs = invoke_many([
                            {"name": str(branch["name"]), "lease": lease, "request": request}
                            for branch, lease, request in prepared
                        ])
                        outputs.update(dict(batch_outputs))
                    except Exception as exc:
                        errors["batch"] = type(exc).__name__
                else:
                    with ThreadPoolExecutor(max_workers=len(prepared), thread_name_prefix="vdnc-cap") as pool:
                        futures = {
                            pool.submit(self.executor.invoke, lease, request): str(branch["name"])
                            for branch, lease, request in prepared
                        }
                        for future in as_completed(futures):
                            name = futures[future]
                            try:
                                outputs[name] = future.result()
                            except Exception as exc:
                                errors[name] = type(exc).__name__

                branch_nodes: list[dict[str, Any]] = []
                verified_candidates: dict[str, Any] = {}
                raw_candidates: dict[str, Any] = {}
                failed_names: list[str] = []
                for branch, _lease, request in prepared:
                    name = str(branch["name"])
                    if name not in outputs:
                        failed_names.append(name)
                        branch_nodes.append({
                            "name": name,
                            "request_digest": _sha(request),
                            "status": "deadline_exceeded" if name in timed_out else "invoke_failed",
                            "error_class": "DeadlineExceeded" if name in timed_out else errors.get(name, errors.get("batch", "MissingBatchOutput")),
                        })
                        continue
                    value = outputs[name]
                    ok, failures = _verify_rules(value, list(branch["rules"]), verified)
                    branch_nodes.append({
                        "name": name,
                        "request_digest": _sha(request),
                        "output_digest": _sha(value),
                        "rules_digest": _sha(branch["rules"]),
                        "status": "verified" if ok else "verification_failed",
                        "failures": failures,
                    })
                    if ok:
                        raw_candidates[str(branch["dst"])] = value
                        verified_candidates[str(branch["verified_dst"])] = value
                    else:
                        failed_names.append(name)
                node = {
                    "op": "cap.parallel",
                    "instruction": idx,
                    "atomic_commit": not failed_names,
                    "branches": branch_nodes,
                }
                graph_nodes.append(node)
                verification_nodes.append(node)
                if failed_names:
                    prefix = "runtime_parallel_deadline_exceeded:" if timed_out else "runtime_parallel_failed:"
                    raise execution_failure(
                        prefix + ",".join(failed_names),
                        idx,
                    )
                raw.update(raw_candidates)
                verified.update(verified_candidates)

            elif inst.op == "ret":
                value = verified[str(a["src"])]
                return CapabilityDataflowExecutionResult(
                    output=value,
                    program_digest=program.digest,
                    verified=True,
                    executed_invocations=invocations,
                    execution_graph_digest=_sha({"program": program.digest, "nodes": graph_nodes}),
                    verification_chain_digest=_sha(verification_nodes),
                )

        raise CapabilityDataflowError("program_did_not_return")


class InMemoryDataflowHost:
    """Deterministic provider-internal host. Provider identity never leaves this object."""

    def __init__(self):
        self._handlers: dict[str, Callable[[Mapping[str, Any]], Any]] = {}
        self._providers: dict[str, str] = {}
        self.invocations = 0

    def register(self, lease: PortableCapabilityLease, *, provider_id: str, handler: Callable[[Mapping[str, Any]], Any]) -> None:
        self._handlers[lease.opaque_handle] = handler
        self._providers[lease.opaque_handle] = provider_id

    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        handler = self._handlers.get(lease.opaque_handle)
        if handler is None:
            raise CapabilityDataflowError("unknown_opaque_lease_handle")
        self.invocations += 1
        return handler(request)

    def internal_provider_for(self, lease: PortableCapabilityLease) -> str:
        return self._providers[lease.opaque_handle]
