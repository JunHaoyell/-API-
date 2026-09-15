from __future__ import annotations

import copy
from typing import Any

from experiments.parallel_dataflow_fixture import ParallelBranchHost, parallel_program
from experiments.branch_dataflow_fixture import lease_for
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram
from vdnc_vm.portable_capability import PortableCapabilityLease


def deadline_program(deadline_ms: int = 100) -> CapabilityDataflowProgram:
    data = copy.deepcopy(parallel_program().as_dict())
    data["version"] = "vdnc-cap-isa/0.5"
    data["instructions"][3]["op"] = "cap.parallel.deadline"
    data["instructions"][3]["args"]["deadline_ms"] = deadline_ms
    return CapabilityDataflowProgram.from_dict(data)


def execution_fixture(*, deadline_ms: int = 100, **host_kwargs: Any) -> tuple[CapabilityDataflowProgram, dict[str, PortableCapabilityLease], ParallelBranchHost]:
    leases = {stage: lease_for(stage, f"experiment-055-{stage}") for stage in ("left", "right", "consumer")}
    return deadline_program(deadline_ms), leases, ParallelBranchHost(leases, **host_kwargs)
