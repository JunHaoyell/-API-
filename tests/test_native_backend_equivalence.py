from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from experiments.native_backend_equivalence_boundary import run_case as boundary_case
from experiments.native_backend_equivalence_enforcement import run_case as enforcement_case
from experiments.native_backend_equivalence_fixture import (
    EXPORT_ID, TORCHSCRIPT_ID, abstract_task, build_registry, canonical_expected_digest,
    torch_export_model_bytes,
)
from vdnc_vm.runtime import NeuralCapabilityVM


class NativeBackendEquivalenceTests(unittest.TestCase):
    def test_torch_export_artifact_is_real_pt2_archive(self):
        payload = torch_export_model_bytes()
        self.assertTrue(payload.startswith(b"PK"))
        self.assertGreater(len(payload), 1000)

    def test_both_native_backends_execute_same_semantics(self):
        result = enforcement_case("cross_backend_equivalence")
        self.assertEqual("equivalent", result["observed"])
        self.assertEqual(result["total_probes"], result["equivalent_probes"])

    def test_abstract_task_names_no_backend(self):
        program = abstract_task()
        self.assertEqual("neural.transformer.probe", program.steps[0].capability)
        self.assertEqual((), program.steps[0].implementation_manifests)

    def test_resolver_switches_when_torchscript_loader_unavailable(self):
        result = enforcement_case("loader_unavailable_selects_export")
        self.assertEqual("export_selected", result["observed"])
        self.assertEqual(EXPORT_ID, result["selected"])

    def test_corrupt_primary_acquisition_falls_back_to_export(self):
        result = enforcement_case("corrupt_primary_falls_back_export")
        self.assertEqual("export_selected", result["observed"])
        self.assertEqual(EXPORT_ID, result["selected"])

    def test_cached_export_beats_acquirable_torchscript(self):
        result = enforcement_case("cached_export_beats_acquirable_torchscript")
        self.assertEqual("export_selected", result["observed"])

    def test_untrusted_export_is_filtered(self):
        result = enforcement_case("untrusted_export_filtered")
        self.assertEqual("torchscript_selected", result["observed"])
        self.assertIn((EXPORT_ID, "publisher_key_untrusted"), result["rejections"])

    def test_no_backend_available_rejects_before_worker(self):
        result = enforcement_case("no_backend_available_preworker")
        self.assertEqual("preworker_rejected", result["observed"])
        self.assertEqual(0, result["worker_start_delta"])

    def test_legacy_backend_lock_in_is_reproduced(self):
        self.assertEqual("implementation_named", boundary_case("application_names_backend", "legacy"))
        self.assertEqual("abstract_capability", boundary_case("application_names_backend", "hardened"))

    def test_abstract_resolver_returns_canonical_output(self):
        ids = [101, 7592, 2088, 102]
        with tempfile.TemporaryDirectory() as tmp:
            reg, _ = build_registry(Path(tmp) / "vm")
            report = NeuralCapabilityVM(registry=reg).run(abstract_task(ids))
            self.assertEqual(canonical_expected_digest(ids), report.final_output)
            self.assertIn(report.steps["probe"].selected_capability, {TORCHSCRIPT_ID, EXPORT_ID})


if __name__ == "__main__":
    unittest.main()
