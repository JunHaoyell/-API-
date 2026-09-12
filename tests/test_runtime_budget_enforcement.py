from __future__ import annotations

import json
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.capability_resolver_fixture import signer
from experiments.runtime_budget_fixture import (
    GIB,
    MIB,
    UnavailableRuntimeObserver,
    abstract_task,
    add_budget_candidate,
    add_real_workload_candidate,
    build_budget_registry,
    explicit_task,
    measurement,
    replace_with_modified_budget,
    replace_with_rebound_budget,
    set_scripted_measurements,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.runtime_budgets import ProcessRuntimeObserver


class RuntimeBudgetEnforcementTests(unittest.TestCase):
    def test_under_budget_execution_records_measurement(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.fit", installed=True)
        set_scripted_measurements(reg, measurement(rss_mib=2, wall_ms=10, cpu_ms=5))
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.a.fit")
        measured = reg.last_runtime_measurements["impl.a.fit"]
        self.assertEqual(measured.peak_rss_delta_bytes, 2 * MIB)

    def test_rss_over_budget_denies_grant_after_loader(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.rss", installed=True, max_rss_mib=8)
        set_scripted_measurements(reg, measurement(rss_mib=16, wall_ms=5, cpu_ms=2))
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.a.rss"))
        self.assertEqual(cm.exception.status, "runtime_budget_exceeded")
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 1)

    def test_wall_and_cpu_over_budget_are_rejected(self):
        cases = [
            (measurement(rss_mib=1, wall_ms=100, cpu_ms=2), "wall_time"),
            (measurement(rss_mib=1, wall_ms=5, cpu_ms=100), "cpu_time"),
        ]
        for observed, violation in cases:
            with self.subTest(violation=violation):
                reg = build_budget_registry()
                add_budget_candidate(reg, "impl.a.work", installed=True, max_wall_ms=50, max_cpu_ms=50)
                set_scripted_measurements(reg, observed)
                with self.assertRaises(ExecutionFailed) as cm:
                    NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.a.work"))
                self.assertEqual(cm.exception.status, "runtime_budget_exceeded")
                self.assertIn(violation, str(cm.exception))

    def test_over_budget_primary_falls_back_to_compatible_implementation(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.fast", installed=True, min_ram_gib=1, max_rss_mib=8)
        add_budget_candidate(reg, "impl.b.safe", installed=True, min_ram_gib=2, max_rss_mib=8)
        set_scripted_measurements(
            reg,
            measurement(rss_mib=16, wall_ms=5, cpu_ms=2),
            measurement(rss_mib=2, wall_ms=5, cpu_ms=2),
        )
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.safe")
        self.assertIn("impl.a.fast", reg.last_runtime_measurements)
        self.assertIn("impl.b.safe", reg.last_runtime_measurements)

    def test_missing_budget_profile_is_filtered_before_loader(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.missing", installed=True, attach_budget=False, min_ram_gib=1)
        add_budget_candidate(reg, "impl.b.good", installed=True, min_ram_gib=2)
        set_scripted_measurements(reg, measurement())
        before = reg.artifact_loaders.execution_calls
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.missing", "runtime_budget_profile_missing"), report.steps["probe"].resolution_rejections)
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 1)

    def test_modified_budget_cannot_reuse_signature(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.tampered", installed=True, min_ram_gib=1)
        add_budget_candidate(reg, "impl.b.good", installed=True, min_ram_gib=2)
        replace_with_modified_budget(reg, "impl.a.tampered", max_peak_rss_delta_bytes=128 * MIB)
        set_scripted_measurements(reg, measurement())
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.tampered", "publisher_signature_digest_mismatch"), report.steps["probe"].resolution_rejections)

    def test_budget_cannot_be_rebound_to_other_implementation(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.rebound", installed=True, min_ram_gib=1)
        impl_b, *_ = add_budget_candidate(reg, "impl.b.good", installed=True, min_ram_gib=2)
        replace_with_rebound_budget(reg, "impl.a.rebound", impl_b.digest)
        set_scripted_measurements(reg, measurement())
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.rebound", "runtime_budget_binding_mismatch"), report.steps["probe"].resolution_rejections)

    def test_stale_budget_profile_is_rejected_after_release_advance(self):
        reg = build_budget_registry()
        impl, *_ = add_budget_candidate(reg, "impl.a.stale", installed=True, release_epoch=1, min_ram_gib=1)
        add_budget_candidate(reg, "impl.b.good", installed=True, release_epoch=1, min_ram_gib=2)
        s = signer("trusted")
        scope = reg.release_scopes["impl.a.stale"]
        newer = s.sign_release(
            release_scope=scope,
            implementation_id="impl.a.stale",
            release_epoch=2,
            capability_manifest_sha256=reg.manifests["impl.a.stale"].digest,
            implementation_manifest_sha256=impl.digest,
        )
        reg.require_release_authorization("impl.a.stale", newer, release_scope=scope)
        resource = replace(reg.resource_profiles["impl.a.stale"], release_epoch=2)
        reg.require_resource_profile(
            "impl.a.stale", resource, s.sign("resource_profile", resource.digest)
        )
        set_scripted_measurements(reg, measurement())
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.stale", "runtime_budget_release_mismatch"), report.steps["probe"].resolution_rejections)

    def test_budget_signature_must_use_authorizing_publisher(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a.bad-signer", installed=True, min_ram_gib=1)
        add_budget_candidate(reg, "impl.b.good", installed=True, min_ram_gib=2)
        profile = reg.runtime_budget_profiles["impl.a.bad-signer"]
        alt = signer("alternate-budget")
        reg.publisher_trust.trust_key(alt.publisher_id, alt.key_id, alt.public_key_bytes)
        reg.runtime_budget_signatures["impl.a.bad-signer"] = alt.sign("runtime_budget_profile", profile.digest)
        set_scripted_measurements(reg, measurement())
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.bad-signer", "runtime_budget_publisher_mismatch"), report.steps["probe"].resolution_rejections)

    def test_measurement_backend_unavailable_denies_grant(self):
        reg = build_budget_registry()
        add_budget_candidate(reg, "impl.a", installed=True)
        reg.set_runtime_observer(UnavailableRuntimeObserver())
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.a"))
        self.assertEqual(cm.exception.status, "runtime_measurement_unavailable")
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)

    def test_real_process_observer_detects_allocated_rss_in_fresh_worker(self):
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, "-m", "experiments.runtime_budget_rss_probe"],
            cwd=root, capture_output=True, text=True, check=True,
        )
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(result["status"], "runtime_budget_exceeded")
        self.assertGreater(result["measurement"]["peak_rss_delta_bytes"], 8 * MIB)


if __name__ == "__main__":
    unittest.main()
