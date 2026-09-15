from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from experiments.onnxruntime_engine_fixture import build_registry
from experiments.unified_onnx_probe import _host, _program, run_probe
from vdnc_vm.capability_dataflow import (
    CapabilityDataflowExecutionError, CapabilityDataflowProgram,
    CapabilityDataflowStaticVerifier, CapabilityDataflowVM,
)


class UnifiedOnnxProbeTests(unittest.TestCase):
    def test_scalar_equals_rule_rejects_wrong_digest(self):
        with tempfile.TemporaryDirectory() as td:
            registry, _ = build_registry(Path(td), onnx_state="source", torch_state="missing")
            host, contract = _host(registry)
            data = _program(contract).as_dict()
            data["instructions"][2]["args"]["rules"][0]["value"] = "sha256:" + "0" * 64
            with self.assertRaises(CapabilityDataflowExecutionError) as cm:
                CapabilityDataflowVM(host, lease_resolver=host).run(
                    CapabilityDataflowProgram.from_dict(data)
                )
            self.assertIn("equals:mismatch", str(cm.exception))
            self.assertEqual(cm.exception.verified_register_digests, {})

    def test_missing_source_rejects_before_worker(self):
        with tempfile.TemporaryDirectory() as td:
            registry, _ = build_registry(Path(td), onnx_state="missing", torch_state="missing")
            host, contract = _host(registry)
            with self.assertRaisesRegex(Exception, "capability_bind_unresolved"):
                CapabilityDataflowVM(host, lease_resolver=host).run(_program(contract))
            self.assertEqual(registry.artifact_acquirer.acquisition_calls, 0)
            self.assertEqual(registry.last_isolated_worker_results, {})

    def test_static_rejects_provider_metadata_before_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            registry, _ = build_registry(Path(td), onnx_state="source", torch_state="missing")
            host, contract = _host(registry)
            data = _program(contract).as_dict()
            data["instructions"][1]["args"]["provider_id"] = "onnxruntime"
            program = CapabilityDataflowProgram.from_dict(data)
            self.assertFalse(CapabilityDataflowStaticVerifier().verify(program).passed)
            with self.assertRaisesRegex(Exception, "static_verification_failed"):
                CapabilityDataflowVM(host, lease_resolver=host).run(program)
            self.assertEqual(registry.artifact_acquirer.acquisition_calls, 0)

    def test_untrusted_publisher_rejects_before_acquisition(self):
        with tempfile.TemporaryDirectory() as td:
            registry, _ = build_registry(Path(td), onnx_state="source", torch_state="missing")
            host, contract = _host(registry)
            registry.publisher_trust.revoke_key("publisher.vdnc.resolver", "resolver-2026a")
            with self.assertRaisesRegex(Exception, "capability_bind_unresolved"):
                CapabilityDataflowVM(host, lease_resolver=host).run(_program(contract))
            self.assertEqual(registry.artifact_acquirer.acquisition_calls, 0)
            self.assertEqual(registry.last_isolated_worker_results, {})

    def test_corrupt_source_never_reaches_worker(self):
        with tempfile.TemporaryDirectory() as td:
            registry, _ = build_registry(
                Path(td), onnx_state="source", torch_state="missing", onnx_bad_source=True
            )
            host, contract = _host(registry)
            with self.assertRaisesRegex(Exception, "all verified native and managed routes failed"):
                CapabilityDataflowVM(host, lease_resolver=host).run(_program(contract))
            self.assertEqual(registry.last_isolated_worker_results, {})
            self.assertEqual(registry.artifact_acquirer.commits, 0)

    def test_real_cold_and_source_free_warm_onnx_execution(self):
        with tempfile.TemporaryDirectory() as td:
            result = run_probe(Path(td))
            self.assertTrue(result["passed"])
            self.assertEqual(result["cold_acquisition_calls"], 1)
            self.assertEqual(result["warm_acquisition_calls"], 0)
            self.assertEqual(result["warm_source_opens"], 0)


if __name__ == "__main__":
    unittest.main()
