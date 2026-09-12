from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from experiments.independent_engine_boundary import run_case as boundary_case
from experiments.independent_engine_enforcement import run_case as enforcement_case
from experiments.independent_engine_fixture import (
    C_ID, TORCH_ID, abstract_task, build_registry, expected_digest, standalone_c_model_bytes,
)
from vdnc_vm.runtime import NeuralCapabilityVM


class IndependentEngineFamilyTests(unittest.TestCase):
    def test_standalone_c_artifact_is_runtime_neutral_weight_blob(self):
        payload = standalone_c_model_bytes()
        self.assertEqual(b"VDNCMLP1", payload[:8])
        self.assertEqual(200, len(payload))
        self.assertNotIn(b"pytorch", payload.lower())

    def test_cross_engine_outputs_are_numerically_equivalent(self):
        result = enforcement_case("cross_engine_equivalence")
        self.assertEqual("equivalent", result["observed"])
        self.assertEqual(result["total_probes"], result["equivalent_probes"])
        for pair in result["pairs"]:
            self.assertLessEqual(pair["max_abs_diff"], result["tolerance"])
            self.assertTrue(pair["canonical_equal"])

    def test_abstract_task_names_no_engine(self):
        program = abstract_task()
        self.assertEqual("neural.transformer.probe", program.steps[0].capability)
        self.assertEqual((), program.steps[0].implementation_manifests)

    def test_resolver_prefers_smaller_cached_c_engine(self):
        result = enforcement_case("abstract_prefers_smaller_c_choice")
        self.assertEqual("c_selected", result["observed"])
        self.assertEqual(C_ID, result["selected"])

    def test_resolver_switches_to_c_when_torch_loader_unavailable(self):
        result = enforcement_case("torch_loader_unavailable_selects_c")
        self.assertEqual("c_selected", result["observed"])
        self.assertEqual(C_ID, result["selected"])

    def test_corrupt_torch_acquisition_falls_back_to_c(self):
        result = enforcement_case("corrupt_torch_falls_back_c")
        self.assertEqual("c_selected", result["observed"])
        self.assertEqual(C_ID, result["selected"])
        self.assertTrue(any(row[0] == TORCH_ID and row[1] == "artifact_acquisition_integrity_failed" for row in result["routes"]))

    def test_cached_torch_beats_acquirable_c(self):
        result = enforcement_case("cached_torch_beats_acquirable_c")
        self.assertEqual("torch_selected", result["observed"])
        self.assertEqual(TORCH_ID, result["selected"])

    def test_untrusted_c_engine_is_filtered(self):
        result = enforcement_case("untrusted_c_filtered")
        self.assertEqual("torch_selected", result["observed"])
        self.assertIn((C_ID, "publisher_key_untrusted"), result["rejections"])

    def test_no_engine_available_rejects_before_worker(self):
        result = enforcement_case("no_engine_available_preworker")
        self.assertEqual("preworker_rejected", result["observed"])
        self.assertEqual(0, result["worker_start_delta"])

    def test_abstract_resolver_returns_backend_neutral_digest(self):
        ids = [101, 7592, 2088, 102]
        with tempfile.TemporaryDirectory() as tmp:
            reg, _ = build_registry(Path(tmp) / "vm")
            report = NeuralCapabilityVM(registry=reg).run(abstract_task(ids))
            self.assertEqual(expected_digest(ids), report.final_output)
            self.assertIn(report.steps["probe"].selected_capability, {TORCH_ID, C_ID})


if __name__ == "__main__":
    unittest.main()
