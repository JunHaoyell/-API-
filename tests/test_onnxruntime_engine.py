from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from experiments.onnxruntime_engine_boundary import run_case as boundary_case
from experiments.onnxruntime_engine_enforcement import run_case as enforcement_case
from experiments.onnxruntime_engine_fixture import (
    ONNX_ID, TORCH_ID, abstract_task, build_registry, expected_values, onnx_model_bytes,
)
from vdnc_vm.onnx_minimal import evaluate_reference_mlp, validate_reference_mlp
from vdnc_vm.runtime import NeuralCapabilityVM


HAS_ORT = importlib.util.find_spec("onnxruntime") is not None


class OnnxRuntimeEngineTests(unittest.TestCase):
    def test_onnx_artifact_is_standard_wire_graph_without_pytorch_serialization(self):
        payload = onnx_model_bytes()
        summary = validate_reference_mlp(payload)
        self.assertLess(len(payload), 2048)
        self.assertNotIn(b"pytorch", payload.lower())
        self.assertEqual(("MatMul", "Add", "Tanh", "MatMul", "Add"), tuple(x[1] for x in summary["nodes"]))
        self.assertEqual(("input",), summary["inputs"])
        self.assertEqual(("output",), summary["outputs"])

    def test_onnx_artifact_weights_match_frozen_reference_semantics(self):
        ids = [101, 7592, 2088, 102]
        actual = evaluate_reference_mlp(onnx_model_bytes(), [v / 65535.0 for v in ids])
        expected = expected_values(ids)
        self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, expected)), 1e-6)

    def test_abstract_task_names_no_engine(self):
        program = abstract_task()
        self.assertEqual("neural.transformer.probe", program.steps[0].capability)
        self.assertEqual((), program.steps[0].implementation_manifests)

    @unittest.skipUnless(HAS_ORT, "real ONNX Runtime execution is reproduced on a host with onnxruntime installed")
    def test_onnxruntime_executes_real_model_inside_sandbox(self):
        result = enforcement_case("onnxruntime_native_inference")
        self.assertEqual("correct", result["observed"])
        self.assertEqual("ONNX Runtime/CPUExecutionProvider", result["metrics"]["runtime_family"])
        self.assertEqual(1, result["metrics"]["native_inference_calls"])
        self.assertNotEqual("none", result["metrics"]["platform_sandbox_backend"])

    @unittest.skipUnless(HAS_ORT, "cross-engine equivalence needs real ONNX Runtime")
    def test_pytorch_and_onnxruntime_are_numerically_equivalent(self):
        result = enforcement_case("cross_engine_equivalence")
        self.assertEqual("equivalent", result["observed"])
        self.assertEqual(result["total_probes"], result["equivalent_probes"])
        for pair in result["pairs"]:
            self.assertLessEqual(pair["max_abs_diff"], result["tolerance"])
            self.assertTrue(pair["canonical_equal"])

    def test_resolver_switches_to_torch_when_onnx_loader_unavailable(self):
        result = enforcement_case("onnx_loader_unavailable_selects_torch")
        self.assertEqual("torch_selected", result["observed"])
        self.assertEqual(TORCH_ID, result["selected"])

    def test_corrupt_onnx_acquisition_falls_back_to_torch(self):
        result = enforcement_case("corrupt_onnx_falls_back_torch")
        self.assertEqual("torch_selected", result["observed"])
        self.assertTrue(any(row[0] == ONNX_ID and row[1] == "artifact_acquisition_integrity_failed" for row in result["routes"]))

    def test_cached_torch_beats_acquirable_onnx(self):
        result = enforcement_case("cached_torch_beats_acquirable_onnx")
        self.assertEqual("torch_selected", result["observed"])
        self.assertEqual(TORCH_ID, result["selected"])

    def test_untrusted_onnx_engine_is_filtered(self):
        result = enforcement_case("untrusted_onnx_filtered")
        self.assertEqual("torch_selected", result["observed"])
        self.assertIn((ONNX_ID, "publisher_key_untrusted"), result["rejections"])

    def test_no_engine_available_rejects_before_worker(self):
        result = enforcement_case("no_engine_available_preworker")
        self.assertEqual("preworker_rejected", result["observed"])
        self.assertEqual(0, result["worker_start_delta"])

    @unittest.skipIf(HAS_ORT, "this regression specifically verifies the dependency-missing preload path")
    def test_missing_onnxruntime_preload_is_precise_loader_error_then_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg, _ = build_registry(Path(tmp) / "vm")
            report = NeuralCapabilityVM(registry=reg).run(abstract_task())
            step = report.steps["probe"]
            self.assertEqual(TORCH_ID, step.selected_capability)
            self.assertIn((ONNX_ID, "artifact_loader_error", "fallback"), [(r.capability, r.outcome, r.action) for r in step.routes])

    def test_legacy_application_engine_lock_in_is_reproduced(self):
        self.assertEqual("onnx_engine_named", boundary_case("application_names_engine", "legacy"))
        self.assertEqual("abstract_capability", boundary_case("application_names_engine", "hardened"))


if __name__ == "__main__":
    unittest.main()
