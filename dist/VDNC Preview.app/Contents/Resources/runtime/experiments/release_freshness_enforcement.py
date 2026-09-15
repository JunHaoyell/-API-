from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from experiments.publisher_identity_fixture import task
from experiments.release_freshness_fixture import (
    RELEASE_SCOPE,
    make_release_registry,
    wire_persistent,
)
from vdnc_vm.bundles import PersistentBundlePublicationStore
from vdnc_vm.release_freshness import PersistentReleaseFreshnessStore
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/release-freshness-enforcement.json"


def _target_run(reg, impl):
    before = reg.artifact_loaders.execution_calls
    try:
        out = NeuralCapabilityVM(reg).run(task(impl)).final_output
        return "completed", reg.artifact_loaders.execution_calls - before, None, out
    except ExecutionFailed as exc:
        return "failed", reg.artifact_loaders.execution_calls - before, exc.status, None


def _floor(reg) -> int | None:
    value = reg.release_freshness.floor("publisher.alpha", RELEASE_SCOPE)
    return None if value is None else value.release_epoch


def run_case(case_id: str) -> dict:
    with tempfile.TemporaryDirectory() as root:
        if case_id == "initial_release_executes":
            reg, impl, _ = make_release_registry("v1", 1)
            wire_persistent(reg, impl, root, tag="v1", install_all=True)
            observed, calls, status, out = _target_run(reg, impl)
            return {"observed": observed, "loader_calls": calls, "status": status, "output": out, "floor_epoch": _floor(reg)}

        if case_id == "higher_release_upgrade_executes":
            reg1, impl1, _ = make_release_registry("v1", 1)
            wire_persistent(reg1, impl1, root, tag="v1", install_all=True)
            NeuralCapabilityVM(reg1).run(task(impl1))
            reg5, impl5, _ = make_release_registry("v5", 5)
            wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            observed, calls, status, out = _target_run(reg5, impl5)
            return {"observed": observed, "loader_calls": calls, "status": status, "output": out, "floor_epoch": _floor(reg5)}

        if case_id == "old_release_replay_stops_preloader":
            reg5, impl5, _ = make_release_registry("v5", 5)
            wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            NeuralCapabilityVM(reg5).run(task(impl5))
            reg1, impl1, _ = make_release_registry("v1", 1)
            wire_persistent(reg1, impl1, root, tag="v1", install_all=True)
            observed, calls, status, _ = _target_run(reg1, impl1)
            return {"observed": observed, "loader_calls": calls, "status": status, "floor_epoch": _floor(reg1)}

        if case_id == "same_epoch_conflict_stops_preloader":
            reg5, impl5, _ = make_release_registry("v5", 5)
            wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            NeuralCapabilityVM(reg5).run(task(impl5))
            regx, implx, _ = make_release_registry("v5-conflict", 5)
            wire_persistent(regx, implx, root, tag="v5-conflict", install_all=True)
            observed, calls, status, _ = _target_run(regx, implx)
            return {"observed": observed, "loader_calls": calls, "status": status, "floor_epoch": _floor(regx)}

        if case_id == "rotated_key_higher_release_executes":
            reg5, impl5, _ = make_release_registry("v5", 5)
            wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            NeuralCapabilityVM(reg5).run(task(impl5))
            reg6, impl6, _ = make_release_registry("v6", 6, signer="alpha-new", trust_labels=("alpha-new",))
            wire_persistent(reg6, impl6, root, tag="v6", install_all=True)
            observed, calls, status, out = _target_run(reg6, impl6)
            return {"observed": observed, "loader_calls": calls, "status": status, "output": out, "floor_epoch": _floor(reg6)}

        if case_id == "old_key_lower_release_rejected_after_rotation":
            reg6, impl6, _ = make_release_registry("v6", 6, signer="alpha-new", trust_labels=("alpha-new",))
            wire_persistent(reg6, impl6, root, tag="v6", install_all=True)
            NeuralCapabilityVM(reg6).run(task(impl6))
            reg4, impl4, _ = make_release_registry("v4", 4)
            wire_persistent(reg4, impl4, root, tag="v4", install_all=True)
            observed, calls, status, _ = _target_run(reg4, impl4)
            return {"observed": observed, "loader_calls": calls, "status": status, "floor_epoch": _floor(reg4)}

        if case_id == "cached_current_offline_executes":
            reg5, impl5, _ = make_release_registry("v5", 5)
            _, acquirer = wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            NeuralCapabilityVM(reg5).run(task(impl5))
            before_acq = acquirer.acquisition_calls
            observed, calls, status, out = _target_run(reg5, impl5)
            return {"observed": observed, "loader_calls": calls, "status": status, "output": out, "floor_epoch": _floor(reg5), "new_acquisitions": acquirer.acquisition_calls - before_acq}

        if case_id == "failed_future_release_does_not_raise_floor":
            reg5, impl5, _ = make_release_registry("v5", 5)
            wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            NeuralCapabilityVM(reg5).run(task(impl5))
            reg6, impl6, _ = make_release_registry("v6", 6)
            broken = impl6.artifacts[-1].artifact_id
            wire_persistent(reg6, impl6, root, tag="v6", install_all=False, broken_artifact_id=broken)
            before = reg6.artifact_loaders.execution_calls
            try:
                NeuralCapabilityVM(reg6).run(task(impl6))
            except ExecutionFailed:
                pass
            failed_calls = reg6.artifact_loaders.execution_calls - before
            floor_after_failure = _floor(reg6)
            reg5b, impl5b, _ = make_release_registry("v5", 5)
            wire_persistent(reg5b, impl5b, root, tag="v5", install_all=True)
            current_ok = NeuralCapabilityVM(reg5b).run(task(impl5b)).final_output == "2"
            observed = "current_survives" if floor_after_failure == 5 and current_ok else "failed"
            return {"observed": observed, "loader_calls": failed_calls, "floor_epoch": floor_after_failure, "current_release_still_executable": current_ok}

        if case_id == "hard_crash_after_pointer_recovers_floor":
            reg1, impl1, _ = make_release_registry("v1", 1)
            wire_persistent(reg1, impl1, root, tag="v1", install_all=True)
            NeuralCapabilityVM(reg1).run(task(impl1))
            cmd = [
                sys.executable, "-m", "experiments.release_freshness_crash_worker",
                "--root", root, "--tag", "v5", "--epoch", "5",
                "--point", "bundle_active:after_replace", "--exit", "95",
            ]
            proc = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8)
            pubs = PersistentBundlePublicationStore(root)
            fresh = PersistentReleaseFreshnessStore(root)
            floor_before = fresh.floor("publisher.alpha", RELEASE_SCOPE)
            fresh.recover(pubs)
            floor_after = fresh.floor("publisher.alpha", RELEASE_SCOPE)
            reg_old, impl_old, _ = make_release_registry("v1", 1)
            wire_persistent(reg_old, impl_old, root, tag="v1", install_all=True)
            before = reg_old.artifact_loaders.execution_calls
            try:
                NeuralCapabilityVM(reg_old).run(task(impl_old))
                blocked = False; status = None
            except ExecutionFailed as exc:
                blocked = exc.status == "publisher_release_rollback"; status = exc.status
            calls = reg_old.artifact_loaders.execution_calls - before
            observed = "rollback_blocked_after_recovery" if proc.returncode == 95 and floor_before is not None and floor_before.release_epoch == 1 and floor_after is not None and floor_after.release_epoch == 5 and blocked else "failed"
            return {"observed": observed, "loader_calls": calls, "status": status, "crash_exit": proc.returncode, "floor_before_recovery": None if floor_before is None else floor_before.release_epoch, "floor_after_recovery": None if floor_after is None else floor_after.release_epoch}

    raise ValueError(case_id)


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--output", required=True); args = ap.parse_args()
    raw = CORPUS.read_bytes(); rows = []
    for case in json.loads(raw):
        obs = run_case(case["id"])
        passed = obs["observed"] == case["expected"] and obs["loader_calls"] == case["expected_loader_calls"]
        rows.append({**case, **obs, "passed": passed})
    report = {
        "experiment": 34,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "pre_loader_nonexecution_cases": sum(r["expected_loader_calls"] == 0 for r in rows),
        "loader_calls_in_nonexecution_cases": sum(r["loader_calls"] for r in rows if r["expected_loader_calls"] == 0),
        "hard_crash_cases": 1,
        "expected_crash_exit": 95,
        "actual_crash_exit": next((r.get("crash_exit") for r in rows if r["id"] == "hard_crash_after_pointer_recovers_floor"), None),
        "rollback_rejections": sum(r.get("status") == "publisher_release_rollback" for r in rows),
        "equivocation_rejections": sum(r.get("status") == "publisher_release_equivocation" for r in rows),
        "failed_future_floor_preserved": sum(r["id"] == "failed_future_release_does_not_raise_floor" and r["passed"] for r in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
