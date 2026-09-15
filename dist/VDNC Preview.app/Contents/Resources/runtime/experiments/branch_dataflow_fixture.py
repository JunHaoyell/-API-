from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowProgram
from vdnc_vm.portable_capability import PortableCapabilityLease


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


BRANCH_CAPABILITY = "neural.text.extract.branch-value"
BRANCH_PROFILE = "vdnc.text.extract.branch-value.v1"
BRANCH_CONTRACT = _digest({
    "capability_id": BRANCH_CAPABILITY,
    "locality": "local_only",
    "output": {"value": "integer"},
    "semantic_profile_id": BRANCH_PROFILE,
})

JOIN_CAPABILITY = "neural.integer.sum-verified-branches"
JOIN_PROFILE = "vdnc.integer.sum-verified-branches.v1"
JOIN_CONTRACT = _digest({
    "capability_id": JOIN_CAPABILITY,
    "locality": "local_only",
    "input": {"left": {"value": "integer"}, "right": {"value": "integer"}},
    "output": {"result": "integer"},
    "semantic_profile_id": JOIN_PROFILE,
})


def lease_for(slot: str, label: str) -> PortableCapabilityLease:
    if slot in {"left", "right"}:
        capability, contract, profile = BRANCH_CAPABILITY, BRANCH_CONTRACT, BRANCH_PROFILE
    elif slot == "consumer":
        capability, contract, profile = JOIN_CAPABILITY, JOIN_CONTRACT, JOIN_PROFILE
    else:
        raise ValueError(slot)
    return PortableCapabilityLease(
        capability_id=capability,
        contract_digest=contract,
        semantic_profile_id=profile,
        semantic_evidence_digest=_digest({"slot": slot, "label": label, "semantic": "verified"}),
        opaque_handle=_digest({"slot": slot, "label": label})[:32],
    )


def branching_program() -> CapabilityDataflowProgram:
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.3",
        "slots": [
            {"name": "left", "capability_id": BRANCH_CAPABILITY, "contract_digest": BRANCH_CONTRACT, "semantic_profile_id": BRANCH_PROFILE},
            {"name": "right", "capability_id": BRANCH_CAPABILITY, "contract_digest": BRANCH_CONTRACT, "semantic_profile_id": BRANCH_PROFILE},
            {"name": "consumer", "capability_id": JOIN_CAPABILITY, "contract_digest": JOIN_CONTRACT, "semantic_profile_id": JOIN_PROFILE},
        ],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "left", "dst": "%left_lease"}},
            {"op": "cap.bind", "args": {"slot": "right", "dst": "%right_lease"}},
            {"op": "cap.bind", "args": {"slot": "consumer", "dst": "%consumer_lease"}},
            {"op": "cap.invoke", "args": {"lease": "%left_lease", "dst": "%raw_left", "request": {"payload": {"prompt": "Return the left value 3.", "response_shape": {"value": "integer"}}}}},
            {"op": "cap.verify", "args": {"src": "%raw_left", "dst": "%verified_left", "rules": [{"type": "json_object"}, {"type": "exact_keys", "value": ["value"]}]}},
            {"op": "cap.invoke", "args": {"lease": "%right_lease", "dst": "%raw_right", "request": {"payload": {"prompt": "Return the right value 4.", "response_shape": {"value": "integer"}}}}},
            {"op": "cap.verify", "args": {"src": "%raw_right", "dst": "%verified_right", "rules": [{"type": "json_object"}, {"type": "exact_keys", "value": ["value"]}]}},
            {"op": "cap.join", "args": {"inputs": {"left": {"$ref": "%verified_left"}, "right": {"$ref": "%verified_right"}}, "dst": "%verified_join"}},
            {"op": "cap.invoke", "args": {"lease": "%consumer_lease", "dst": "%raw_sum", "request": {"payload": {"prompt": "Add the two verified branch values.", "input": {"$ref": "%verified_join"}, "response_shape": {"result": "integer"}}}}},
            {"op": "cap.verify", "args": {"src": "%raw_sum", "dst": "%verified_sum", "rules": [
                {"type": "json_object"},
                {"type": "exact_keys", "value": ["result"]},
                {"type": "field_sum_refs", "path": "result", "refs": [{"$ref": "%verified_left", "path": "value"}, {"$ref": "%verified_right", "path": "value"}]},
            ]}},
            {"op": "ret", "args": {"src": "%verified_sum"}},
        ],
    })


class BranchDataflowHost:
    """Deterministic host that records logical stages without exposing provider data."""

    def __init__(
        self,
        leases: Mapping[str, PortableCapabilityLease],
        *,
        left_output: Any = None,
        right_output: Any = None,
        consumer_delta: int = 0,
    ):
        self._stages = {lease.opaque_handle: slot for slot, lease in leases.items()}
        self.left_output = {"value": 3} if left_output is None else left_output
        self.right_output = {"value": 4} if right_output is None else right_output
        self.consumer_delta = consumer_delta
        self.calls: list[str] = []

    @property
    def invocations(self) -> int:
        return len(self.calls)

    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        stage = self._stages.get(lease.opaque_handle)
        if stage is None:
            raise CapabilityDataflowError("unknown_opaque_lease_handle")
        self.calls.append(stage)
        if stage == "left":
            return self.left_output
        if stage == "right":
            return self.right_output
        joined = request["payload"]["input"]
        return {"result": joined["left"]["value"] + joined["right"]["value"] + self.consumer_delta}


def execution_fixture(**host_kwargs: Any) -> tuple[CapabilityDataflowProgram, dict[str, PortableCapabilityLease], BranchDataflowHost]:
    leases = {slot: lease_for(slot, f"experiment-053-{slot}") for slot in ("left", "right", "consumer")}
    return branching_program(), leases, BranchDataflowHost(leases, **host_kwargs)
