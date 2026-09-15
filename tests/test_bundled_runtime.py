from __future__ import annotations

import unittest

from experiments.bundled_runtime_probe import (
    APP, FRAMEWORKS, INSTALLED_PYTHON_PREFIX, PYTHON, embedded_environment,
    interpreter_dependencies, run_embedded_runtime, signature_valid,
)


class BundledRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not APP.is_dir():
            raise RuntimeError("build macOS preview before running bundled-runtime tests")
        cls.runtime, cls.loads = run_embedded_runtime()

    def test_runtime_and_native_libraries_are_present(self):
        self.assertTrue(PYTHON.is_file())
        for name in ("libpython3.14.dylib", "libcrypto.3.dylib", "libssl.3.dylib", "libzstd.1.5.7.dylib"):
            with self.subTest(name=name):
                self.assertTrue((FRAMEWORKS / name).is_file())

    def test_interpreter_dependency_is_relocatable(self):
        dependencies = interpreter_dependencies()
        self.assertIn("@executable_path/../Frameworks/libpython3.14.dylib", dependencies)
        self.assertNotIn(INSTALLED_PYTHON_PREFIX, dependencies)

    def test_runtime_uses_only_bundle_for_python_components(self):
        app_prefix = str(APP.resolve())
        self.assertTrue(self.runtime["prefix"].startswith(app_prefix))
        self.assertTrue(self.runtime["base_prefix"].startswith(app_prefix))
        self.assertTrue(all(path.startswith(app_prefix) for path in self.runtime["module_paths"].values()))
        self.assertFalse(any(INSTALLED_PYTHON_PREFIX in line for line in self.loads))
        self.assertFalse(self.runtime["user_site_enabled"])

    def test_embedded_runtime_executes_verified_neural_path(self):
        self.assertEqual(self.runtime["output"], "negative")
        self.assertTrue(self.runtime["verified"])

    def test_environment_and_signature_prevent_bundle_mutation(self):
        env = embedded_environment()
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")
        self.assertTrue(signature_valid())


if __name__ == "__main__":
    unittest.main()
