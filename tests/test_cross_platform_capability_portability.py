from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from experiments.cross_platform_capability_boundary import run_case as boundary_case
from experiments.cross_platform_capability_enforcement import run_case as enforcement_case
from experiments.cross_platform_capability_fixture import NONCE, candidate, portable_request, vm
from experiments.cross_platform_live_compare import compare


class CrossPlatformCapabilityPortabilityTests(unittest.TestCase):
    def test_legacy_os_provider_binding_reproduces_portability_failure(self):
        case = {"class": "adversarial"}
        self.assertEqual("portability_failure", boundary_case(case, "legacy"))
        self.assertEqual("portable_contract", boundary_case(case, "hardened"))

    def test_same_contract_digest_across_os(self):
        self.assertEqual("same_digest", enforcement_case("same_contract_digest_across_os")["observed"])

    def test_public_lease_is_provider_and_platform_blind(self):
        result = enforcement_case("public_lease_surface_provider_blind")
        self.assertEqual("provider_blind", result["observed"])
        self.assertEqual([], result["leaks"])

    def test_macos_windows_linux_can_bind_same_request(self):
        for case_id in (
            "macos_apple_satisfies_contract",
            "windows_phi_satisfies_contract",
            "linux_chrome_satisfies_contract",
        ):
            self.assertEqual("bound", enforcement_case(case_id)["observed"])

    def test_provider_replacement_preserves_contract_semantics(self):
        result = enforcement_case("windows_aion_replacement_same_contract")
        self.assertEqual("portable_across_replacement", result["observed"])
        self.assertEqual(result["phi"]["contract_digest"], result["aion"]["contract_digest"])
        self.assertEqual(result["phi"]["semantic_profile_id"], result["aion"]["semantic_profile_id"])

    def test_platform_fallbacks_do_not_change_app_contract(self):
        for case_id in ("macos_chrome_fallback", "windows_chrome_fallback", "linux_foundry_fallback"):
            self.assertEqual("bound", enforcement_case(case_id)["observed"])

    def test_foreign_host_candidate_is_rejected(self):
        self.assertEqual("rejected", enforcement_case("foreign_host_candidate_rejected")["observed"])

    def test_semantic_evidence_is_bound_to_native_attestation_and_nonce(self):
        self.assertEqual("rejected", enforcement_case("semantic_native_binding_mismatch_rejected")["observed"])
        self.assertEqual("rejected", enforcement_case("semantic_nonce_replay_rejected")["observed"])

    def test_remote_semantics_and_provider_leaks_are_rejected(self):
        self.assertEqual("rejected", enforcement_case("remote_inference_semantics_rejected")["observed"])
        self.assertEqual("rejected", enforcement_case("provider_identity_leak_rejected")["observed"])

    def test_semantic_invariant_failure_is_rejected(self):
        self.assertEqual("rejected", enforcement_case("semantic_invariant_failure_rejected")["observed"])

    def test_no_conformant_candidate_rejects_before_application_execution(self):
        result = enforcement_case("no_conformant_candidate_preexecution_reject")
        self.assertEqual("preexecution_reject", result["observed"])
        self.assertEqual(0, result["execution_attempts"])

    def test_public_schema_is_stable_across_five_backends(self):
        self.assertEqual("stable_schema", enforcement_case("public_schema_stable_across_backends")["observed"])

    def test_application_request_does_not_name_os_or_provider(self):
        raw = json.dumps(portable_request().as_dict(), sort_keys=True).lower()
        for term in ("macos", "windows", "linux", "apple", "chrome", "phi", "aion", "foundry"):
            self.assertNotIn(term, raw)

    def test_live_compare_requires_two_distinct_os_families(self):
        base = {
            "host": {"os_family": "macos"},
            "contract_digest": portable_request().contract_digest,
            "semantic_profile_id": portable_request().semantic_profile_id,
            "conformance_passed": True,
        }
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.json"
            b = Path(td) / "b.json"
            a.write_text(json.dumps(base), encoding="utf-8")
            b.write_text(json.dumps(base), encoding="utf-8")
            self.assertFalse(compare([a, b])["cross_platform_portability_demonstrated"])
            base2 = dict(base)
            base2["host"] = {"os_family": "linux"}
            b.write_text(json.dumps(base2), encoding="utf-8")
            self.assertTrue(compare([a, b])["cross_platform_portability_demonstrated"])


if __name__ == "__main__":
    unittest.main()
