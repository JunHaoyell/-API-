from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from experiments.bundled_runtime_probe import run_embedded_runtime
from experiments.relocated_distribution_probe import (
    DMG, SOURCE_APP, architectures, sanitized_environment,
)


class RelocatedDistributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="vdnc-exp065-tests-") as td:
            root = Path(td)
            env = sanitized_environment(root, root)
            cls.arm, _ = run_embedded_runtime(SOURCE_APP, architecture="arm64", base_environment=env)
            cls.x86, _ = run_embedded_runtime(SOURCE_APP, architecture="x86_64", base_environment=env)

    def test_app_and_interpreter_are_universal2(self):
        self.assertEqual(
            set(architectures(SOURCE_APP / "Contents/MacOS/VDNCPreview")),
            {"arm64", "x86_64"},
        )
        self.assertEqual(
            set(architectures(SOURCE_APP / "Contents/MacOS/python3")),
            {"arm64", "x86_64"},
        )

    def test_dmg_has_valid_udif_trailer(self):
        self.assertTrue(DMG.is_file())
        with DMG.open("rb") as stream:
            stream.seek(-512, 2)
            self.assertEqual(stream.read(4), b"koly")

    def test_arm64_and_x86_64_execute_same_verified_result(self):
        self.assertEqual((self.arm["machine"], self.arm["output"], self.arm["verified"]), ("arm64", "negative", True))
        self.assertEqual((self.x86["machine"], self.x86["output"], self.x86["verified"]), ("x86_64", "negative", True))

    def test_sanitized_environment_has_no_python_or_dyld_injection(self):
        env = sanitized_environment(Path("/tmp/home"), Path("/tmp/runtime"))
        self.assertFalse(any(name.startswith(("PYTHON", "DYLD")) for name in env))


if __name__ == "__main__":
    unittest.main()
