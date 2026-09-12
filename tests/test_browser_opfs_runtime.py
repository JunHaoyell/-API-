from __future__ import annotations

import hashlib
import json
import subprocess
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from experiments.browser_opfs_boundary import run_case as boundary_case
from experiments.browser_opfs_fixture import BROWSER_ROOT, BrowserFixtureServer, model_descriptor
from experiments.onnxruntime_engine_fixture import onnx_model_bytes


class BrowserOpfsRuntimeTests(unittest.TestCase):
    def test_model_descriptor_matches_standard_onnx_artifact(self):
        payload = onnx_model_bytes()
        descriptor = model_descriptor()
        self.assertEqual(len(payload), descriptor["modelSize"])
        self.assertEqual(hashlib.sha256(payload).hexdigest(), descriptor["modelSha256"])
        self.assertEqual(529, len(payload))

    def test_browser_package_pins_onnxruntime_web(self):
        package = json.loads((BROWSER_ROOT / "package.json").read_text("utf-8"))
        self.assertEqual("1.29.0", package["dependencies"]["onnxruntime-web"])

    def test_browser_app_has_no_remote_inference_endpoint(self):
        source = (BROWSER_ROOT / "app.js").read_text("utf-8")
        self.assertNotIn("/api/infer", source)
        self.assertIn("navigator.storage.getDirectory", source)
        self.assertIn("executionProviders: ['wasm']", source)
        self.assertIn("crypto.subtle.digest('SHA-256'", source)

    def test_browser_javascript_parses(self):
        completed = subprocess.run(["node", "--check", str(BROWSER_ROOT / "app.js")], capture_output=True, text=True)
        self.assertEqual(0, completed.returncode, completed.stderr)

    def test_fixture_serves_exact_onnx_and_config(self):
        with BrowserFixtureServer() as server:
            model = urllib.request.urlopen(server.base_url + "/model.onnx?source=good", timeout=5).read()
            config_js = urllib.request.urlopen(server.base_url + "/config.js", timeout=5).read().decode("utf-8")
        self.assertEqual(onnx_model_bytes(), model)
        self.assertIn(model_descriptor()["modelSha256"], config_js)

    def test_fixture_tamper_and_truncation_change_bytes(self):
        with BrowserFixtureServer() as server:
            corrupt = urllib.request.urlopen(server.base_url + "/model.onnx?source=corrupt", timeout=5).read()
            truncated = urllib.request.urlopen(server.base_url + "/model.onnx?source=truncated", timeout=5).read()
        original = onnx_model_bytes()
        self.assertEqual(len(original), len(corrupt))
        self.assertNotEqual(hashlib.sha256(original).digest(), hashlib.sha256(corrupt).digest())
        self.assertLess(len(truncated), len(original))

    def test_fixture_offline_source_is_503(self):
        with BrowserFixtureServer() as server:
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(server.base_url + "/model.onnx?source=offline", timeout=5)
        self.assertEqual(503, raised.exception.code)

    def test_legacy_browser_boundary_is_reproduced(self):
        self.assertEqual("user_file_picker", boundary_case("application_requires_user_file_picker", "legacy"))
        self.assertEqual("automatic_origin_acquisition", boundary_case("application_requires_user_file_picker", "hardened"))
        self.assertEqual("remote_api", boundary_case("remote_inference_fallback", "legacy"))
        self.assertEqual("no_remote_inference", boundary_case("remote_inference_fallback", "hardened"))

    def test_hardened_boundary_repairs_or_fails_closed(self):
        self.assertEqual("cache_repair", boundary_case("tampered_cached_model", "hardened"))
        self.assertEqual("fail_closed", boundary_case("tampered_cached_model_source_unavailable", "hardened"))
        self.assertEqual("fail_closed_no_commit", boundary_case("tampered_network_model", "hardened"))
        self.assertEqual("zero_model_fetch", boundary_case("warm_model_network_redundancy", "hardened"))


if __name__ == "__main__":
    unittest.main()
