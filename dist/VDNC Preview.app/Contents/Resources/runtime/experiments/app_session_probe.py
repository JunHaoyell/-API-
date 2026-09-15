from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from experiments.capability_dataflow_fixture import composed_program, host_for, lease_for
from vdnc_vm.app_sessions import DurableAppSessionStore
from vdnc_vm.capability_dataflow import CapabilityDataflowVM


def run_probe(root: Path) -> dict:
    program = composed_program()
    a, b = lease_for("producer", "a"), lease_for("consumer", "b")
    invocations = {"runs": 0}
    def runner(p):
        invocations["runs"] += 1
        host = host_for(a, b, producer_provider="internal.native", consumer_provider="internal.managed")
        return CapabilityDataflowVM(host).run(p, {"producer": a, "consumer": b})

    store = DurableAppSessionStore(root)
    queued = store.submit(program, idempotency_key="verified-task")
    completed = store.run(queued["task_id"], runner)
    reopened = DurableAppSessionStore(root)
    restored = reopened.get(queued["task_id"])
    duplicate = reopened.submit(program, idempotency_key="verified-task")

    failed_task = reopened.submit(program, idempotency_key="failed-task")
    failed = reopened.run(
        failed_task["task_id"],
        lambda _p: (_ for _ in ()).throw(RuntimeError("internal provider path must stay private")),
    )

    crash_task = reopened.submit(program, idempotency_key="crash-task")
    internal = reopened._payload["tasks"][crash_task["task_id"]]
    internal["state"] = "running"
    internal["attempt"] = 1
    internal["progress"] = "executing_uncommitted"
    internal["result"] = {"output": "unverified partial value"}
    reopened._commit()
    recovered_store = DurableAppSessionStore(root)
    recovered = recovered_store.get(crash_task["task_id"])
    retried = recovered_store.run(crash_task["task_id"], runner)

    public_text = json.dumps(
        {"queued": queued, "completed": completed, "failed": failed, "recovered": recovered, "retried": retried},
        sort_keys=True,
    ).lower()
    checks = {
        "queued_has_no_result": "result" not in queued,
        "verified_result_committed": completed.get("state") == "completed" and completed.get("result", {}).get("verified") is True,
        "restart_preserves_exact_public_result": restored == completed,
        "idempotent_duplicate_returns_same_task": duplicate["task_id"] == queued["task_id"],
        "failure_has_no_result": failed.get("state") == "failed" and "result" not in failed,
        "failure_message_redacted": "internal provider path" not in json.dumps(failed).lower(),
        "crash_recovers_without_partial_result": recovered.get("state") == "interrupted" and "result" not in recovered,
        "interrupted_task_retries_to_verified_completion": retried.get("state") == "completed" and retried.get("attempt") == 2,
        "public_records_are_route_blind": all(x not in public_text for x in ("provider", "backend", "model", "opaque_handle", "internal.native", "internal.managed")),
        "completed_task_executed_once": invocations["runs"] == 2,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "passed_checks": sum(checks.values()),
        "total_checks": len(checks),
        "sample_completed": completed,
        "sample_failed": failed,
        "sample_recovered": recovered,
        "sample_retried": retried,
    }


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="vdnc-exp061-") as td:
        result = run_probe(Path(td))
    output = Path(args.output); output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"experiment": 61, "result": result}, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"experiment": 61, "passed": result["passed"], "checks": f"{result['passed_checks']}/{result['total_checks']}"}))
    if not result["passed"]: raise SystemExit(1)


if __name__ == "__main__": main()
