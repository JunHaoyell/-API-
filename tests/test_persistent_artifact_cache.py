import json
import tempfile
import unittest
from pathlib import Path

from vdnc_vm.acquisition import (
    ArtifactAcquisitionInterruptedError,
    ArtifactChunkPlan,
    ArtifactSourceRegistry,
    VerifiedArtifactAcquirer,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactIntegrityError, ArtifactUnavailableError
from vdnc_vm.persistent_store import PersistentArtifactStore


def artifact(payload: bytes, artifact_id: str = "artifact:persistent") -> ArtifactDescriptor:
    return ArtifactDescriptor.from_bytes(
        artifact_id, payload, role="program", media_type="application/octet-stream"
    )


class SimulatedCrash(RuntimeError):
    pass


class PersistentArtifactStoreTests(unittest.TestCase):
    def test_committed_artifact_survives_store_restart(self):
        payload = b"persistent-model-v1"
        descriptor = artifact(payload)
        with tempfile.TemporaryDirectory() as root:
            PersistentArtifactStore(root).install(descriptor, payload)
            reopened = PersistentArtifactStore(root)
            self.assertEqual(reopened.snapshot(descriptor).payload, payload)

    def test_staging_is_never_visible_and_is_cleaned_on_restart(self):
        payload = b"partial-model-data"
        descriptor = artifact(payload)
        with tempfile.TemporaryDirectory() as root:
            store = PersistentArtifactStore(root)
            token = store.begin_staging(descriptor)
            store.append_staging(token, payload[:7])
            with self.assertRaises(ArtifactUnavailableError):
                store.snapshot(descriptor)
            reopened = PersistentArtifactStore(root)
            with self.assertRaises(ArtifactUnavailableError):
                reopened.snapshot(descriptor)
            self.assertEqual(list(reopened.staging_dir.iterdir()), [])
            self.assertGreaterEqual(reopened.recovery_cleanup_count, 1)

    def test_resume_checkpoint_survives_store_and_acquirer_restart(self):
        payload = b"0123456789abcdefghijklmnopqrstuvwxyz"
        descriptor = artifact(payload)
        plan = ArtifactChunkPlan.from_bytes(descriptor, payload, chunk_size=8)
        with tempfile.TemporaryDirectory() as root:
            sources = ArtifactSourceRegistry()
            attempts = []

            def ranged(offset):
                attempts.append(offset)
                if len(attempts) == 1:
                    yield payload[:19]
                    raise ConnectionError("network lost")
                yield payload[offset:]

            sources.register_range("source", ranged)
            first_store = PersistentArtifactStore(root)
            first = VerifiedArtifactAcquirer(first_store, sources)
            first.bind_resumable(descriptor, "source", plan)
            with self.assertRaises(ArtifactAcquisitionInterruptedError):
                first.acquire(descriptor)

            second_store = PersistentArtifactStore(root)
            second = VerifiedArtifactAcquirer(second_store, sources)
            second.bind_resumable(descriptor, "source", plan)
            snapshot = second.acquire(descriptor)
            self.assertEqual(snapshot.payload, payload)
            self.assertEqual(attempts, [0, 16])
            self.assertEqual(second.reused_verified_chunks, 2)
            self.assertEqual(second_store.resume_entries(), 0)

    def test_corrupted_committed_file_fails_closed_after_restart(self):
        payload = b"trusted-content"
        descriptor = artifact(payload)
        with tempfile.TemporaryDirectory() as root:
            store = PersistentArtifactStore(root)
            store.install(descriptor, payload)
            path = store.committed_path_for(descriptor)
            path.write_bytes(b"tampered-content")
            reopened = PersistentArtifactStore(root)
            with self.assertRaises(ArtifactIntegrityError):
                reopened.snapshot(descriptor)

    def test_crash_before_replace_preserves_existing_committed_artifact(self):
        payload = b"stable-committed-artifact"
        descriptor = artifact(payload)
        with tempfile.TemporaryDirectory() as root:
            PersistentArtifactStore(root).install(descriptor, payload)

            def crash(point):
                if point == "commit:after_temp_fsync":
                    raise SimulatedCrash(point)

            store = PersistentArtifactStore(root, crash_hook=crash)
            token = store.begin_staging(descriptor)
            store.append_staging(token, payload)
            with self.assertRaises(SimulatedCrash):
                store.commit_staging(token, descriptor)

            reopened = PersistentArtifactStore(root)
            self.assertEqual(reopened.snapshot(descriptor).payload, payload)
            self.assertEqual(list(reopened.staging_dir.iterdir()), [])
            self.assertEqual(list(reopened.committed_dir.glob(".*.tmp.*")), [])

    def test_crash_after_replace_recovers_committed_artifact_and_cleans_staging(self):
        payload = b"newly-published-artifact"
        descriptor = artifact(payload)
        with tempfile.TemporaryDirectory() as root:
            def crash(point):
                if point == "commit:after_replace":
                    raise SimulatedCrash(point)

            store = PersistentArtifactStore(root, crash_hook=crash)
            token = store.begin_staging(descriptor)
            store.append_staging(token, payload)
            with self.assertRaises(SimulatedCrash):
                store.commit_staging(token, descriptor)

            reopened = PersistentArtifactStore(root)
            self.assertEqual(reopened.snapshot(descriptor).payload, payload)
            self.assertEqual(list(reopened.staging_dir.iterdir()), [])

    def test_orphan_atomic_temp_is_never_executable(self):
        payload = b"expected-artifact"
        descriptor = artifact(payload)
        with tempfile.TemporaryDirectory() as root:
            store = PersistentArtifactStore(root)
            orphan = store.committed_dir / ".fake.bin.tmp.deadbeef"
            orphan.write_bytes(payload)
            reopened = PersistentArtifactStore(root)
            self.assertFalse(orphan.exists())
            with self.assertRaises(ArtifactUnavailableError):
                reopened.snapshot(descriptor)

    def test_tampered_resume_chunk_is_revalidated_after_restart(self):
        payload = b"abcdefgh" * 6
        descriptor = artifact(payload)
        plan = ArtifactChunkPlan.from_bytes(descriptor, payload, chunk_size=8)
        with tempfile.TemporaryDirectory() as root:
            store = PersistentArtifactStore(root)
            key = store.begin_resume(descriptor, plan.digest)
            store.append_resume_chunk(key, payload[:8])
            chunk = store.resume_path_for(descriptor, plan.digest) / "chunk-00000000.bin"
            chunk.write_bytes(b"!" + payload[1:8])

            sources = ArtifactSourceRegistry()
            sources.register_bytes("source", payload, chunk_size=7)
            reopened = PersistentArtifactStore(root)
            acquirer = VerifiedArtifactAcquirer(reopened, sources)
            acquirer.bind_resumable(descriptor, "source", plan)
            snapshot = acquirer.acquire(descriptor)
            self.assertEqual(snapshot.payload, payload)
            self.assertEqual(sources.requested_offsets, [0])
            self.assertEqual(acquirer.resume_resets, 1)

    def test_torn_resume_binding_fails_closed(self):
        payload = b"abcdefgh" * 4
        descriptor = artifact(payload)
        plan = ArtifactChunkPlan.from_bytes(descriptor, payload, chunk_size=8)
        with tempfile.TemporaryDirectory() as root:
            store = PersistentArtifactStore(root)
            store.begin_resume(descriptor, plan.digest)
            binding = store.resume_path_for(descriptor, plan.digest) / "binding.json"
            binding.write_text('{"artifact_id":', encoding="utf-8")
            reopened = PersistentArtifactStore(root)
            self.assertEqual(reopened.resume_entries(), 0)
            key = reopened.begin_resume(descriptor, plan.digest)
            self.assertEqual(reopened.resume_size(key), 0)
            self.assertGreaterEqual(reopened.recovery_cleanup_count, 1)

    def test_resume_gap_is_rejected(self):
        payload = b"abcdefgh" * 5
        descriptor = artifact(payload)
        plan = ArtifactChunkPlan.from_bytes(descriptor, payload, chunk_size=8)
        with tempfile.TemporaryDirectory() as root:
            store = PersistentArtifactStore(root)
            key = store.begin_resume(descriptor, plan.digest)
            directory = store.resume_path_for(descriptor, plan.digest)
            (directory / "chunk-00000001.bin").write_bytes(payload[8:16])
            with self.assertRaises(ArtifactIntegrityError):
                store.resume_chunks_snapshot(key)


if __name__ == "__main__":
    unittest.main()
