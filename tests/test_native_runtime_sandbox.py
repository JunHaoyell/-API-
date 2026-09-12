from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from experiments.native_runtime_boundary import run_case as boundary_case
from experiments.native_runtime_enforcement import run_case as enforcement_case
from experiments.native_runtime_fixture import build_registry, expected_digest, task, torchscript_model_bytes
from vdnc_vm.runtime import NeuralCapabilityVM


class NativeRuntimeSandboxTests(unittest.TestCase):
    def test_torchscript_artifact_is_loadable_by_libtorch(self):
        import torch
        payload = torchscript_model_bytes()
        self.assertTrue(payload.startswith(b"PK"))
        module = torch.jit.load(io.BytesIO(payload), map_location="cpu")
        self.assertTrue(callable(module))

    def test_hardened_vm_runs_real_native_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg, name, *_ = build_registry(Path(tmp) / "vm", hardened=True)
            ids = [101, 7592, 2088, 102]
            output = NeuralCapabilityVM(registry=reg).run(task(reg, name, ids)).final_output
            self.assertEqual(expected_digest(ids), output)
            metrics = reg.last_isolated_worker_results[name]
            self.assertEqual(1, metrics["native_inference_calls"])
            self.assertNotEqual("none", metrics["platform_sandbox_backend"])

    def test_hardened_vm_is_zero_copy_and_zero_rehash(self):
        result = enforcement_case("zero_copy_handoff")
        self.assertEqual("zero_copy", result["observed"])
        result = enforcement_case("warm_attestation_zero_rehash")
        self.assertEqual("zero_rehash", result["observed"])

    def test_different_inputs_change_native_output(self):
        self.assertEqual("distinct", enforcement_case("distinct_inputs")["observed"])

    def test_legacy_native_host_read_is_actually_allowed(self):
        self.assertEqual("allowed", boundary_case("native_host_read", "legacy"))

    def test_kernel_sandbox_denies_native_host_read_and_write(self):
        self.assertEqual("os_denied", enforcement_case("native_host_read_denied")["observed"])
        self.assertEqual("os_denied", enforcement_case("native_host_write_denied")["observed"])

    def test_kernel_sandbox_denies_native_model_mutation(self):
        result = enforcement_case("native_model_mutation_denied")
        self.assertEqual("os_denied", result["observed"])
        self.assertTrue(result["artifact_intact"])

    def test_kernel_sandbox_denies_native_network_and_exec(self):
        self.assertEqual("os_denied", enforcement_case("native_network_denied")["observed"])
        self.assertEqual("os_denied", enforcement_case("native_exec_denied")["observed"])

    def test_private_scratch_remains_available(self):
        self.assertEqual("completed", enforcement_case("native_scratch_allowed")["observed"])

    def test_tamper_is_rejected_before_worker_start(self):
        result = enforcement_case("tampered_model_denied_before_worker")
        self.assertEqual("integrity_denied", result["observed"])
        self.assertEqual(0, result["worker_start_delta"])


if __name__ == "__main__":
    unittest.main()
