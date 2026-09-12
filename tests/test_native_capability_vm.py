from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

from experiments.native_capability_boundary import run_case as boundary_case
from experiments.native_capability_enforcement import run_case as enforcement_case
from experiments.native_capability_fixture import NONCE, attestation, resolver, text_contract
from vdnc_vm.native_capability import NativeCapabilityAttestation

ROOT = Path(__file__).resolve().parents[1]


class NativeCapabilityVMTests(unittest.TestCase):
    def test_application_contract_is_provider_blind(self):
        result = enforcement_case("application_contract_contains_no_provider_or_model")
        self.assertEqual("provider_blind", result["observed"])

    def test_on_device_verified_provider_beats_browser_managed_local(self):
        result = enforcement_case("prefer_verified_on_device_over_browser_local")
        self.assertEqual("apple_selected", result["observed"])
        self.assertNotIn("model", result["binding"])
        self.assertTrue(result["binding"]["opaque_handle"])

    def test_unavailable_provider_falls_back(self):
        self.assertEqual("chrome_selected", enforcement_case("apple_unavailable_falls_back_chrome")["observed"])

    def test_untrusted_adapter_cannot_self_attest(self):
        result = enforcement_case("untrusted_adapter_filtered")
        self.assertEqual("chrome_selected", result["observed"])
        apple = next(row for row in result["audit"] if row["provider_id"].startswith("apple"))
        self.assertIn("adapter_untrusted", apple["reasons"])

    def test_stale_nonce_is_rejected(self):
        result = enforcement_case("stale_nonce_filtered")
        self.assertEqual("chrome_selected", result["observed"])
        apple = next(row for row in result["audit"] if row["provider_id"].startswith("apple"))
        self.assertIn("probe_nonce_mismatch", apple["reasons"])

    def test_challenge_failure_is_not_a_capability(self):
        result = enforcement_case("challenge_failure_filtered")
        self.assertEqual("chrome_selected", result["observed"])
        apple = next(row for row in result["audit"] if row["provider_id"].startswith("apple"))
        self.assertIn("challenge_failed", apple["reasons"])

    def test_remote_provider_is_filtered_for_local_contract(self):
        self.assertEqual("apple_selected", enforcement_case("local_only_filters_remote_even_if_feature_richer")["observed"])

    def test_webnn_is_not_misclassified_as_text_generation(self):
        result = enforcement_case("webnn_not_text_generation_provider")
        self.assertEqual("no_binding", result["observed"])
        self.assertIn("capability_missing", result["audit"][0]["reasons"])

    def test_feature_and_context_floors_are_enforced(self):
        self.assertEqual("no_binding", enforcement_case("required_feature_enforced")["observed"])
        self.assertEqual("no_binding", enforcement_case("context_floor_enforced")["observed"])

    def test_attestation_digest_binds_observed_capabilities(self):
        self.assertEqual("digest_changed", enforcement_case("attestation_digest_changes_on_observation_change")["observed"])

    def test_no_candidate_rejects_before_binding(self):
        result = enforcement_case("no_verified_candidate_rejects_before_bind")
        self.assertEqual("prebind_rejected", result["observed"])
        self.assertEqual(0, result["execution_attempts"])

    def test_boundary_reproduces_provider_lock_in(self):
        self.assertEqual("chrome.language-model", boundary_case("application_names_provider", "legacy"))
        self.assertEqual("abstract_capability", boundary_case("application_names_provider", "hardened"))

    def test_browser_probe_javascript_parses(self):
        app = ROOT / "browser/experiment049/app.js"
        completed = subprocess.run(["node", "--check", str(app)], capture_output=True, text=True)
        self.assertEqual(0, completed.returncode, completed.stderr)
        source = app.read_text("utf-8")
        self.assertIn("LanguageModel.availability", source)
        self.assertIn("navigator.ml.createContext", source)
        self.assertNotIn("/api/infer", source)

    def test_downloadable_is_not_ready_without_completed_challenge(self):
        binding, audit = resolver().resolve(
            text_contract(allow_platform_managed_download=True),
            [attestation("chrome", availability="downloadable", executed=False, passed=False, offline=False)],
            expected_nonce=NONCE,
        )
        self.assertIsNone(binding)
        self.assertIn("provider_not_ready_after_allowed_provisioning", audit[0]["reasons"])


if __name__ == "__main__":
    unittest.main()
