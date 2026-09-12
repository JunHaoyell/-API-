from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from experiments.platform_sandbox_fixture import (
    add_hardened_candidate,
    budget,
    build_hardened_registry,
    direct_step,
    explicit_task,
    payload,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactIntegrityError
from vdnc_vm.isolated_workers import IsolatedWorkerError, IsolatedWorkerExecutor
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.platform_sandbox import detect_platform_sandbox
from vdnc_vm.runtime import NeuralCapabilityVM


class PlatformOSSandboxAttestationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vdnc-exp043-test-")
        self.root = Path(self.tmp.name)
        self.store = PersistentArtifactStore(self.root / "cache", enable_cache_attestation=True)
        self.data = payload("attested", size_bytes=2 * 1024 * 1024)
        self.desc = ArtifactDescriptor.from_bytes(
            "artifact:exp043:direct", self.data,
            role="model", media_type="application/octet-stream",
        )
        self.store.install(self.desc, self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def require_native(self):
        info = detect_platform_sandbox()
        if not info.available:
            self.skipTest(info.detail)
        return info

    def snapshot(self):
        return self.store.attested_file_snapshot(self.desc)

    def run_worker(self, action: str, target: str | None = None, *, native: bool):
        snap = self.snapshot()
        executor = IsolatedWorkerExecutor(startup_timeout_seconds=10)
        result = executor.execute(
            "vdnc.mmap-io-probe/v1",
            (snap,),
            direct_step(action, target),
            {}, [], budget(),
            confine_io=True,
            native_sandbox=native,
        )
        return executor, result

    def test_attestation_warm_hit_avoids_second_full_hash(self):
        first = self.snapshot()
        att = self.store.cache_attestations
        self.assertIsNotNone(att)
        self.assertEqual(first.verification_mode, "attested")
        self.assertEqual(att.full_hash_verifications, 1)
        self.assertEqual(att.full_hash_bytes, len(self.data))
        second = self.snapshot()
        self.assertEqual(second.attestation_digest, first.attestation_digest)
        self.assertEqual(att.full_hash_verifications, 1)
        self.assertEqual(att.attestation_hits, 1)

    def test_content_tamper_invalidates_attestation_and_full_hash_rejects(self):
        snap = self.snapshot()
        path = Path(snap.path)
        with open(path, "r+b") as fh:
            first = fh.read(1)
            fh.seek(0)
            fh.write(bytes([first[0] ^ 1]))
            fh.flush(); os.fsync(fh.fileno())
        with self.assertRaises(ArtifactIntegrityError):
            self.snapshot()
        self.assertGreaterEqual(self.store.cache_attestations.full_hash_verifications, 2)

    def test_forged_attestation_mac_never_authorizes_without_rehash(self):
        self.snapshot()
        att = self.store.cache_attestations
        record = att.record_path(self.desc.artifact_id, self.desc.sha256, self.desc.size_bytes)
        value = json.loads(record.read_text("utf-8"))
        value["mac_sha256"] = "hmac-sha256:" + ("0" * 64)
        record.write_text(json.dumps(value), encoding="utf-8")
        before = att.full_hash_verifications
        snap = self.snapshot()
        self.assertEqual(snap.verification_mode, "attested")
        self.assertEqual(att.full_hash_verifications, before + 1)
        self.assertGreaterEqual(att.invalid_attestations, 1)

    def test_python_audit_only_boundary_is_bypassed_by_native_read(self):
        secret = self.root / "secret.txt"
        secret.write_text("native-secret")
        _, result = self.run_worker("native_read_path", str(secret), native=False)
        self.assertTrue(str(result.output).startswith("sha256:"))

    def test_native_sandbox_blocks_ctypes_read_write_exec(self):
        self.require_native()
        secret = self.root / "secret.txt"; secret.write_text("native-secret")
        target = self.root / "write.txt"
        for action, arg in (
            ("native_read_path", str(secret)),
            ("native_write_path", str(target)),
            ("native_write_path", self.snapshot().path),
            ("native_exec", None),
        ):
            with self.subTest(action=action):
                with self.assertRaises(IsolatedWorkerError) as cm:
                    self.run_worker(action, arg, native=True)
                self.assertEqual(cm.exception.status, "isolated_worker_os_sandbox_denied")
        self.assertFalse(target.exists())

    def test_native_sandbox_blocks_native_network_connect(self):
        self.require_native()
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0)); server.listen(1)
        port = server.getsockname()[1]
        accepted = []
        stop = threading.Event()
        def waiter():
            server.settimeout(1.0)
            try:
                conn, _ = server.accept(); accepted.append(True); conn.close()
            except OSError:
                pass
            finally:
                stop.set()
        thread = threading.Thread(target=waiter, daemon=True); thread.start()
        try:
            with self.assertRaises(IsolatedWorkerError) as cm:
                self.run_worker("native_network", f"127.0.0.1:{port}", native=True)
            self.assertEqual(cm.exception.status, "isolated_worker_os_sandbox_denied")
            stop.wait(1.2)
            self.assertEqual(accepted, [])
        finally:
            server.close(); thread.join(timeout=1)

    def test_native_sandbox_allows_private_native_scratch_write(self):
        info = self.require_native()
        executor, result = self.run_worker("native_scratch", native=True)
        self.assertTrue(str(result.output).startswith("sha256:"))
        self.assertEqual(executor.native_sandbox_starts, 1)
        self.assertEqual(result.platform_sandbox_backend, info.backend)

    def test_attested_worker_does_not_rehash_artifact(self):
        self.require_native()
        executor, result = self.run_worker("digest", native=True)
        self.assertEqual(result.output, self.desc.sha256)
        self.assertEqual(result.artifact_rehash_bytes, 0)
        self.assertEqual(executor.worker_artifact_rehash_bytes, 0)

    def test_attested_identity_swap_is_rejected_before_loader(self):
        self.require_native()
        snap = self.snapshot()
        path = Path(snap.path)
        replacement = self.root / "replacement.bin"
        replacement.write_bytes(self.data)
        os.replace(replacement, path)
        with self.assertRaises(IsolatedWorkerError) as cm:
            IsolatedWorkerExecutor().execute(
                "vdnc.mmap-io-probe/v1", (snap,), direct_step("digest"), {}, [], budget(),
                confine_io=True, native_sandbox=True,
            )
        self.assertEqual(cm.exception.status, "isolated_worker_artifact_identity_failed")

    def test_full_vm_uses_attested_cache_and_native_sandbox(self):
        self.require_native()
        reg = build_hardened_registry(self.root / "vm-cache")
        _, desc, _, _ = add_hardened_candidate(
            reg, "impl.native", artifact_payload=payload("vm-native", size_bytes=3 * 1024 * 1024)
        )
        report = NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.native"))
        self.assertEqual(report.final_output, desc.sha256)
        metrics = reg.last_isolated_worker_results["impl.native"]
        self.assertEqual(metrics["artifact_rehash_bytes"], 0)
        self.assertNotEqual(metrics["platform_sandbox_backend"], "none")
        att = reg.artifacts.cache_attestations
        self.assertEqual(att.full_hash_verifications, 1)
        self.assertEqual(att.full_hash_bytes, desc.size_bytes)
        # Warm execution uses the MACed stat binding and performs no second host hash.
        NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.native"))
        self.assertEqual(att.full_hash_verifications, 1)
        self.assertGreaterEqual(att.attestation_hits, 1)


if __name__ == "__main__":
    unittest.main()
