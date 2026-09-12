from __future__ import annotations

import threading
import time
from typing import Any, Mapping

from experiments.branch_dataflow_fixture import (
    BRANCH_CAPABILITY,
    BRANCH_CONTRACT,
    BRANCH_PROFILE,
    JOIN_CAPABILITY,
    JOIN_CONTRACT,
    JOIN_PROFILE,
    lease_for,
)
from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowProgram
from vdnc_vm.portable_capability import PortableCapabilityLease


def parallel_program() -> CapabilityDataflowProgram:
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.4",
        "slots": [
            {"name": "left", "capability_id": BRANCH_CAPABILITY, "contract_digest": BRANCH_CONTRACT, "semantic_profile_id": BRANCH_PROFILE},
            {"name": "right", "capability_id": BRANCH_CAPABILITY, "contract_digest": BRANCH_CONTRACT, "semantic_profile_id": BRANCH_PROFILE},
            {"name": "consumer", "capability_id": JOIN_CAPABILITY, "contract_digest": JOIN_CONTRACT, "semantic_profile_id": JOIN_PROFILE},
        ],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "left", "dst": "%left_lease"}},
            {"op": "cap.bind", "args": {"slot": "right", "dst": "%right_lease"}},
            {"op": "cap.bind", "args": {"slot": "consumer", "dst": "%consumer_lease"}},
            {"op": "cap.parallel", "args": {"branches": [
                {
                    "name": "left",
                    "lease": "%left_lease",
                    "dst": "%raw_left",
                    "verified_dst": "%verified_left",
                    "request": {"payload": {"prompt": "Return the left value 3.", "response_shape": {"value": "integer"}}},
                    "rules": [{"type": "json_object"}, {"type": "exact_keys", "value": ["value"]}],
                },
                {
                    "name": "right",
                    "lease": "%right_lease",
                    "dst": "%raw_right",
                    "verified_dst": "%verified_right",
                    "request": {"payload": {"prompt": "Return the right value 4.", "response_shape": {"value": "integer"}}},
                    "rules": [{"type": "json_object"}, {"type": "exact_keys", "value": ["value"]}],
                },
            ]}},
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


class ParallelBranchHost:
    def __init__(
        self,
        leases: Mapping[str, PortableCapabilityLease],
        *,
        left_output: Any = None,
        right_output: Any = None,
        delays: Mapping[str, float] | None = None,
        raise_stage: str | None = None,
    ):
        self._stages = {lease.opaque_handle: slot for slot, lease in leases.items()}
        self.outputs = {
            "left": {"value": 3} if left_output is None else left_output,
            "right": {"value": 4} if right_output is None else right_output,
        }
        self.delays = dict(delays or {})
        self.raise_stage = raise_stage
        self.started: list[str] = []
        self.completed: list[str] = []
        self._active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    @property
    def invocations(self) -> int:
        return len(self.started)

    def invoke(self, lease: PortableCapabilityLease, request: Mapping[str, Any]) -> Any:
        stage = self._stages.get(lease.opaque_handle)
        if stage is None:
            raise CapabilityDataflowError("unknown_opaque_lease_handle")
        with self._lock:
            self.started.append(stage)
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            time.sleep(self.delays.get(stage, 0.0))
            if stage == self.raise_stage:
                raise RuntimeError(f"fixture failure: {stage}")
            if stage in self.outputs:
                return self.outputs[stage]
            joined = request["payload"]["input"]
            return {"result": joined["left"]["value"] + joined["right"]["value"]}
        finally:
            with self._lock:
                self._active -= 1
                self.completed.append(stage)


def execution_fixture(**host_kwargs: Any) -> tuple[CapabilityDataflowProgram, dict[str, PortableCapabilityLease], ParallelBranchHost]:
    leases = {stage: lease_for(stage, f"experiment-054-{stage}") for stage in ("left", "right", "consumer")}
    return parallel_program(), leases, ParallelBranchHost(leases, **host_kwargs)
