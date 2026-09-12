from __future__ import annotations

import json

from experiments.runtime_budget_fixture import add_real_workload_candidate, build_budget_registry, explicit_task
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.runtime_budgets import ProcessRuntimeObserver


def main() -> None:
    reg = build_budget_registry()
    add_real_workload_candidate(
        reg,
        "impl.real-rss",
        allocate_mib=32,
        sleep_ms=40,
        max_rss_mib=8,
        max_wall_ms=500,
        max_cpu_ms=500,
    )
    reg.set_runtime_observer(ProcessRuntimeObserver(sample_interval_seconds=0.001))
    try:
        NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.real-rss"))
        status = "completed"
    except ExecutionFailed as exc:
        status = exc.status
    measurement = reg.last_runtime_measurements.get("impl.real-rss")
    print(json.dumps({
        "status": status,
        "measurement": measurement.as_dict() if measurement is not None else None,
    }))


if __name__ == "__main__":
    main()
