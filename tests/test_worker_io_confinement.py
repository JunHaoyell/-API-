from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from experiments.worker_io_fixture import (
    add_confined_candidate,
    budget,
    build_confined_registry,
    direct_step,
    explicit_task,
    payload,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactSnapshot
from vdnc_vm.isolated_workers import IsolatedWorkerError, IsolatedWorkerExecutor
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import NeuralCapabilityVM


class WorkerIOConfinementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vdnc-exp042-test-")
        self.root = Path(self.tmp.name)
        self.store = PersistentArtifactStore(self.root / "cache")
        self.data = payload("direct", size_bytes=2 * 1024 * 1024)
        self.desc = ArtifactDescriptor.from_bytes(
            "artifact:exp042:direct", self.data, role="model", media_type="application/octet-stream"
        )
        self.store.install(self.desc, self.data)
        self.file_snapshot = self.store.file_snapshot(self.desc)
        self.bytes_snapshot = ArtifactSnapshot(self.desc, self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hardened(self, action: str, target: Path | None = None):
        executor = IsolatedWorkerExecutor()
        return executor, executor.execute(
            "vdnc.mmap-io-probe/v1",
            (self.file_snapshot,),
            direct_step(action, None if target is None else str(target)),
            {}, [], budget(), confine_io=True,
        )

    def test_file_handoff_is_zero_copy_and_digest_matches(self):
        executor, result = self.run_hardened("digest")
        self.assertEqual(result.output, self.desc.sha256)
        self.assertEqual(executor.copied_artifact_bytes, 0)
        self.assertEqual(executor.file_handoffs, 1)
        self.assertEqual(executor.confined_starts, 1)

    def test_arbitrary_host_read_is_denied(self):
        secret = self.root / "host-secret.txt"; secret.write_text("secret")
        with self.assertRaises(IsolatedWorkerError) as cm:
            self.run_hardened("read_path", secret)
        self.assertEqual(cm.exception.status, "isolated_worker_io_denied")

    def test_project_file_read_is_denied(self):
        project_readme = Path(__file__).resolve().parents[1] / "README.md"
        with self.assertRaises(IsolatedWorkerError) as cm:
            self.run_hardened("read_path", project_readme)
        self.assertEqual(cm.exception.status, "isolated_worker_io_denied")

    def test_arbitrary_host_write_is_denied(self):
        target = self.root / "host-write.txt"
        with self.assertRaises(IsolatedWorkerError) as cm:
            self.run_hardened("write_path", target)
        self.assertEqual(cm.exception.status, "isolated_worker_io_denied")
        self.assertFalse(target.exists())

    def test_host_delete_is_denied(self):
        target = self.root / "keep.txt"; target.write_text("keep")
        with self.assertRaises(IsolatedWorkerError) as cm:
            self.run_hardened("delete_path", target)
        self.assertEqual(cm.exception.status, "isolated_worker_io_denied")
        self.assertTrue(target.exists())

    def test_host_mkdir_is_denied(self):
        target = self.root / "new-dir"
        with self.assertRaises(IsolatedWorkerError) as cm:
            self.run_hardened("mkdir_path", target)
        self.assertEqual(cm.exception.status, "isolated_worker_io_denied")
        self.assertFalse(target.exists())

    def test_committed_artifact_mutation_is_denied(self):
        before = Path(self.file_snapshot.path).read_bytes()
        with self.assertRaises(IsolatedWorkerError) as cm:
            self.run_hardened("mutate_artifact")
        self.assertEqual(cm.exception.status, "isolated_worker_io_denied")
        self.assertEqual(Path(self.file_snapshot.path).read_bytes(), before)

    def test_network_and_subprocess_are_denied(self):
        for action in ("network", "subprocess"):
            with self.subTest(action=action):
                with self.assertRaises(IsolatedWorkerError) as cm:
                    self.run_hardened(action)
                self.assertEqual(cm.exception.status, "isolated_worker_io_denied")

    def test_private_scratch_write_is_allowed(self):
        executor, result = self.run_hardened("scratch")
        self.assertTrue(result.output.startswith("sha256:"))
        self.assertEqual(executor.copied_artifact_bytes, 0)

    def test_parent_file_identity_swap_is_detected_before_loader(self):
        snap = self.store.file_snapshot(self.desc)
        path = Path(snap.path)
        replacement = self.root / "replacement.bin"
        replacement.write_bytes(b"x" * len(self.data))
        os.replace(replacement, path)
        with self.assertRaises(IsolatedWorkerError) as cm:
            IsolatedWorkerExecutor().execute(
                "vdnc.mmap-io-probe/v1", (snap,), direct_step("digest"), {}, [], budget(), confine_io=True
            )
        self.assertEqual(cm.exception.status, "isolated_worker_artifact_identity_failed")

    def test_full_vm_uses_persistent_file_snapshot_without_artifact_copy(self):
        reg = build_confined_registry(self.root / "vm-cache")
        _, desc, _, _ = add_confined_candidate(reg, "impl.safe", artifact_payload=payload("vm", size_bytes=3 * 1024 * 1024))
        report = NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.safe"))
        self.assertEqual(report.final_output, desc.sha256)
        self.assertEqual(reg.isolated_worker_executor.copied_artifact_bytes, 0)
        self.assertEqual(reg.isolated_worker_executor.file_handoffs, 1)


if __name__ == "__main__":
    unittest.main()
