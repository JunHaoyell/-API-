from __future__ import annotations

import unittest
import os

from experiments.isolated_worker_fixture import (
    WORKER_SIDE_EFFECTS,
    abstract_task,
    add_isolated_candidate,
    build_isolated_registry,
    explicit_task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.isolated_workers import IsolatedWorkerExecutor
from vdnc_vm.runtime_budgets import RuntimeBudgetProfile
from vdnc_vm.artifacts import ArtifactSnapshot
from experiments.neural_execution_fixture import descriptors, asset_payloads
from types import SimpleNamespace


class IsolatedWorkerContainmentTests(unittest.TestCase):
    def test_normal_worker_completes_and_records_result(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.safe", max_rss_mib=64, max_wall_ms=500, max_cpu_ms=500)
        report = NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.safe"))
        self.assertEqual(report.steps["probe"].selected_capability, "impl.safe")
        self.assertEqual(reg.isolated_worker_executor.completed, 1)
        self.assertEqual(reg.last_isolated_worker_results["impl.safe"]["exit_code"], 0)

    def test_memory_limit_kills_worker_without_killing_host(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.mem", allocate_mib=64, max_rss_mib=8, max_wall_ms=1000, max_cpu_ms=1000)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.mem"))
        self.assertEqual(cm.exception.status, "isolated_worker_memory_exceeded")
        self.assertEqual(reg.isolated_worker_executor.killed_for_memory, 1)
        add_isolated_candidate(reg, "impl.after", max_rss_mib=64)
        self.assertIsNotNone(NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.after")).final_output)

    def test_wall_timeout_kills_worker(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.slow", sleep_ms=250, max_wall_ms=40, max_cpu_ms=1000, max_rss_mib=64)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.slow"))
        self.assertEqual(cm.exception.status, "isolated_worker_timeout")
        self.assertEqual(reg.isolated_worker_executor.killed_for_timeout, 1)

    def test_cpu_limit_kills_worker(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.cpu", cpu_ms=250, max_cpu_ms=40, max_wall_ms=1000, max_rss_mib=64)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.cpu"))
        self.assertEqual(cm.exception.status, "isolated_worker_cpu_exceeded")
        self.assertEqual(reg.isolated_worker_executor.killed_for_cpu, 1)

    def test_hard_exit_is_contained(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.crash", crash_exit=77, max_rss_mib=64)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.crash"))
        self.assertEqual(cm.exception.status, "isolated_worker_crashed")
        self.assertEqual(reg.isolated_worker_executor.crashes, 1)

    def test_python_exception_is_contained(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.error", raise_error=True, max_rss_mib=64)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.error"))
        self.assertEqual(cm.exception.status, "isolated_worker_crashed")

    def test_worker_global_mutation_does_not_reach_host(self):
        WORKER_SIDE_EFFECTS["mutations"] = 0
        os.environ.pop("VDNC_EXP041_WORKER_MUTATION", None)
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.mutate", mutate_global=True, max_rss_mib=64)
        NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.mutate"))
        self.assertEqual(WORKER_SIDE_EFFECTS["mutations"], 0)
        self.assertIsNone(os.environ.get("VDNC_EXP041_WORKER_MUTATION"))

    def test_memory_failure_falls_back_to_safe_worker(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.a.mem", allocate_mib=64, max_rss_mib=8, min_ram_gib=1, max_wall_ms=1000, max_cpu_ms=1000)
        add_isolated_candidate(reg, "impl.b.safe", max_rss_mib=64, min_ram_gib=2)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.safe")
        self.assertEqual(reg.isolated_worker_executor.killed_for_memory, 1)
        self.assertEqual(reg.isolated_worker_executor.completed, 1)

    def test_crashed_primary_falls_back_to_safe_worker(self):
        reg = build_isolated_registry()
        add_isolated_candidate(reg, "impl.a.crash", crash_exit=79, min_ram_gib=1, max_rss_mib=64)
        add_isolated_candidate(reg, "impl.b.safe", min_ram_gib=2, max_rss_mib=64)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.safe")
        self.assertEqual(reg.isolated_worker_executor.crashes, 1)

    def test_real_neural_loader_executes_in_fresh_worker(self):
        model_desc, tokenizer_desc = descriptors()
        payloads = asset_payloads()
        snapshots = (
            ArtifactSnapshot(model_desc, payloads[model_desc.artifact_id]),
            ArtifactSnapshot(tokenizer_desc, payloads[tokenizer_desc.artifact_id]),
        )
        budget = RuntimeBudgetProfile(
            implementation_manifest_sha256="sha256:" + "0" * 64,
            release_epoch=1,
            max_peak_rss_delta_bytes=512 * 1024 * 1024,
            max_wall_millis=5000,
            max_cpu_millis=5000,
        )
        result = IsolatedWorkerExecutor().execute(
            "vdnc.mlp-text-classifier/v1", snapshots,
            SimpleNamespace(id="probe", capability="neural.sentiment.classify", instruction="", input={"text":"I absolutely love this excellent movie"}),
            {}, [], budget,
        )
        self.assertIn(result.output, {"positive", "negative"})
        self.assertEqual(result.exit_code, 0)



if __name__ == "__main__":
    unittest.main()
