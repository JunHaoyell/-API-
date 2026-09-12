import unittest

from experiments.cross_platform_host_probe import summarize_backend_records


class CrossPlatformHostObservabilityTests(unittest.TestCase):
    def test_failed_apple_probe_is_not_silently_dropped(self):
        browser = {
            "available": True,
            "observation_status": "observed",
            "discovery": {"chromeLanguageModel": {"apiPresent": True, "availability": "unavailable"}},
            "offline_challenge_passed": False,
        }
        apple = {
            "available": False,
            "observation_status": "probe_failed",
            "reason": "swift_probe_compile_failed",
        }
        records = summarize_backend_records(browser, apple, host_os="macos")
        self.assertEqual([r["backend_family"] for r in records], ["chrome-language-model", "apple-foundation-models"])
        self.assertEqual(records[1]["availability"], "swift_probe_compile_failed")
        self.assertEqual(records[1]["observation_status"], "probe_failed")

    def test_failed_browser_probe_is_not_misclassified_as_capability_absence(self):
        browser = {
            "available": False,
            "observation_status": "probe_failed",
            "reason": "browser_probe_failed",
            "error": "instrument failure",
        }
        apple = {"available": False, "observation_status": "not_applicable", "reason": "not_macos"}
        records = summarize_backend_records(browser, apple, host_os="linux")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["observation_status"], "probe_failed")
        self.assertEqual(records[0]["availability"], "browser_probe_failed")
        self.assertFalse(records[0]["live_challenge_passed"])

    def test_unavailable_is_retained_as_observation(self):
        browser = {
            "available": True,
            "observation_status": "observed",
            "discovery": {"chromeLanguageModel": {"apiPresent": True, "availability": "unavailable"}},
            "offline_challenge_passed": False,
            "external_page_request_count": 0,
        }
        records = summarize_backend_records(browser, {}, host_os="linux")
        self.assertEqual(records[0]["availability"], "unavailable")
        self.assertEqual(records[0]["rejection_reason"], "availability=unavailable")

    def test_downloadable_is_provisionable_not_absent(self):
        browser = {
            "available": True,
            "observation_status": "observed",
            "allow_platform_download": False,
            "discovery": {"chromeLanguageModel": {"apiPresent": True, "availability": "downloadable"}},
            "offline_challenge_passed": False,
            "external_page_request_count": 0,
        }
        records = summarize_backend_records(browser, {}, host_os="linux")
        self.assertEqual(records[0]["initial_availability"], "downloadable")
        self.assertEqual(records[0]["provisioning_state"], "provisionable_pending_user_activation")
        self.assertEqual(records[0]["rejection_reason"], "platform_provisioning_pending_user_activation")

    def test_provisioned_browser_uses_post_create_availability(self):
        browser = {
            "available": True,
            "observation_status": "observed",
            "allow_platform_download": True,
            "discovery": {"chromeLanguageModel": {"apiPresent": True, "availability": "downloadable"}},
            "prepare": {"ok": True, "availabilityAfterCreate": "available"},
            "challenge": {"ok": True},
            "offline_challenge_passed": True,
            "external_page_request_count": 0,
        }
        records = summarize_backend_records(browser, {}, host_os="linux")
        self.assertEqual(records[0]["availability"], "available")
        self.assertEqual(records[0]["provisioning_state"], "ready_verified")
        self.assertTrue(records[0]["live_challenge_passed"])


if __name__ == "__main__":
    unittest.main()

class AppleProbeSourceShapeTests(unittest.TestCase):
    def test_r3_baseline_is_dedicated_and_has_no_top_level_else_print(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = (root / "native/experiment050/apple_foundation_baseline_probe.swift").read_text()
        self.assertIn("@main", source)
        self.assertIn("#if canImport(FoundationModels)", source)
        self.assertIn("if #available(macOS 26.0, *)", source)
        self.assertIn("sdk_module_unavailable", source)
        self.assertNotIn('#else\nprint(', source)

    def test_r3_structured_probe_is_runtime_availability_guarded(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = (root / "native/experiment050/apple_foundation_structured_probe.swift").read_text()
        self.assertIn("@Generable", source)
        self.assertIn("if #available(macOS 26.0, *)", source)
        self.assertIn("sdk_module_unavailable", source)
