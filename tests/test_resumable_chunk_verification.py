import json
import unittest

from vdnc_vm.acquisition import (
    ArtifactAcquisitionIntegrityError,
    ArtifactAcquisitionInterruptedError,
    ArtifactChunkPlan,
    ArtifactChunkPlanError,
    ArtifactSourceRegistry,
    VerifiedArtifactAcquirer,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactStore, ArtifactUnavailableError
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


def payload(output: str, *, padding: str = "") -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output, "padding": padding},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def artifact(data: bytes, artifact_id: str = "artifact:resume"):
    descriptor = ArtifactDescriptor.from_bytes(
        artifact_id,
        data,
        role="program",
        media_type="application/vnd.vdnc.executable+json",
    )
    return descriptor


class ResumableChunkUnitTests(unittest.TestCase):
    def test_interrupted_transfer_preserves_only_complete_verified_chunks(self):
        data = payload("2", padding="x" * 40)
        descriptor = artifact(data)
        plan = ArtifactChunkPlan.from_bytes(descriptor, data, chunk_size=8)
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()

        def first_attempt(offset):
            self.assertEqual(offset, 0)
            yield data[:19]  # two full chunks + three unverified bytes
            raise OSError("network lost")

        sources.register_range("source", first_attempt)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", plan)
        with self.assertRaises(ArtifactAcquisitionInterruptedError):
            acquirer.acquire(descriptor)
        key = next(iter(store.resume_chunks))
        self.assertEqual(store.resume_size(key), 16)
        self.assertEqual(len(store.resume_chunks_snapshot(key)), 2)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)

    def test_second_attempt_resumes_at_verified_chunk_boundary(self):
        data = payload("2", padding="x" * 40)
        descriptor = artifact(data)
        plan = ArtifactChunkPlan.from_bytes(descriptor, data, chunk_size=8)
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        calls = []

        def ranged(offset):
            calls.append(offset)
            if len(calls) == 1:
                yield data[:17]
                raise ConnectionError("disconnect")
            yield data[offset: offset + 11]
            yield data[offset + 11:]

        sources.register_range("source", ranged)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", plan)
        with self.assertRaises(ArtifactAcquisitionInterruptedError):
            acquirer.acquire(descriptor)
        snapshot = acquirer.acquire(descriptor)
        self.assertEqual(snapshot.payload, data)
        self.assertEqual(calls, [0, 16])
        self.assertEqual(acquirer.resumed_acquisitions, 1)
        self.assertEqual(acquirer.reused_verified_chunks, 2)
        self.assertEqual(store.resume_entries(), 0)

    def test_resume_survives_acquirer_restart(self):
        data = payload("3", padding="y" * 40)
        descriptor = artifact(data)
        plan = ArtifactChunkPlan.from_bytes(descriptor, data, chunk_size=10)
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        attempts = []

        def ranged(offset):
            attempts.append(offset)
            if offset == 0:
                yield data[:23]
                raise OSError("process/network interruption")
            yield data[offset:]

        sources.register_range("source", ranged)
        first = VerifiedArtifactAcquirer(store, sources)
        first.bind_resumable(descriptor, "source", plan)
        with self.assertRaises(ArtifactAcquisitionInterruptedError):
            first.acquire(descriptor)
        second = VerifiedArtifactAcquirer(store, sources)
        second.bind_resumable(descriptor, "source", plan)
        snapshot = second.acquire(descriptor)
        self.assertEqual(snapshot.payload, data)
        self.assertEqual(attempts, [0, 20])
        self.assertEqual(second.reused_verified_chunks, 2)

    def test_corrupted_local_resume_chunk_is_not_reused(self):
        data = payload("4", padding="z" * 40)
        descriptor = artifact(data)
        plan = ArtifactChunkPlan.from_bytes(descriptor, data, chunk_size=8)
        store = ArtifactStore()
        key = store.begin_resume(descriptor, plan.digest)
        store.append_resume_chunk(key, data[:8])
        # Simulate disk/local checkpoint corruption after first attempt.
        store.resume_chunks[key][0] = b"!" + store.resume_chunks[key][0][1:]
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source", data, chunk_size=7)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", plan)
        snapshot = acquirer.acquire(descriptor)
        self.assertEqual(snapshot.payload, data)
        self.assertEqual(sources.requested_offsets, [0])
        self.assertEqual(acquirer.resume_resets, 1)

    def test_source_version_change_during_resume_is_rejected_and_checkpoint_cleared(self):
        good = payload("5", padding="a" * 48)
        bad = bytearray(good)
        bad[24] ^= 1
        bad = bytes(bad)
        descriptor = artifact(good)
        plan = ArtifactChunkPlan.from_bytes(descriptor, good, chunk_size=8)
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        attempt = 0

        def ranged(offset):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                yield good[:17]
                raise ConnectionError("disconnect")
            yield bad[offset:]

        sources.register_range("source", ranged)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", plan)
        with self.assertRaises(ArtifactAcquisitionInterruptedError):
            acquirer.acquire(descriptor)
        with self.assertRaises(ArtifactAcquisitionIntegrityError):
            acquirer.acquire(descriptor)
        self.assertEqual(store.resume_entries(), 0)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)

    def test_wrong_range_response_is_rejected(self):
        data = payload("6", padding="b" * 48)
        descriptor = artifact(data)
        plan = ArtifactChunkPlan.from_bytes(descriptor, data, chunk_size=8)
        store = ArtifactStore()
        key = store.begin_resume(descriptor, plan.digest)
        store.append_resume_chunk(key, data[:8])
        sources = ArtifactSourceRegistry()

        def ignores_range(offset):
            self.assertEqual(offset, 8)
            yield data  # server incorrectly starts at zero

        sources.register_range("source", ignores_range)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", plan)
        with self.assertRaises(ArtifactAcquisitionIntegrityError):
            acquirer.acquire(descriptor)
        self.assertEqual(store.resume_entries(), 0)

    def test_chunk_plan_bound_to_different_artifact_is_rejected(self):
        data_a = payload("7", padding="c" * 32)
        data_b = payload("8", padding="c" * 32)
        descriptor_a = artifact(data_a, "artifact:shared")
        descriptor_b = artifact(data_b, "artifact:shared")
        plan_a = ArtifactChunkPlan.from_bytes(descriptor_a, data_a, chunk_size=8)
        with self.assertRaises(ArtifactChunkPlanError):
            plan_a.assert_descriptor(descriptor_b)

    def test_final_whole_artifact_digest_remains_mandatory(self):
        good = payload("2", padding="d" * 40)
        bad = payload("9", padding="d" * 40)
        self.assertEqual(len(good), len(bad))
        descriptor = artifact(good)
        # Deliberately malicious/untrusted plan: metadata claims to target the good
        # descriptor but its per-chunk hashes describe the bad bytes.
        bad_plan = ArtifactChunkPlan(
            artifact_id=descriptor.artifact_id,
            artifact_sha256=descriptor.sha256,
            artifact_size_bytes=descriptor.size_bytes,
            chunk_size=8,
            chunk_sha256=ArtifactChunkPlan.from_bytes(
                artifact(bad, "artifact:bad"), bad, chunk_size=8
            ).chunk_sha256,
        )
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source", bad, chunk_size=7)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", bad_plan)
        with self.assertRaises(ArtifactAcquisitionIntegrityError):
            acquirer.acquire(descriptor)
        self.assertEqual(store.resume_entries(), 0)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)

    def test_valid_committed_cache_skips_resumable_source(self):
        data = payload("2", padding="e" * 16)
        descriptor = artifact(data)
        plan = ArtifactChunkPlan.from_bytes(descriptor, data, chunk_size=8)
        store = ArtifactStore()
        store.install(descriptor, data)
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source", data, chunk_size=4)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind_resumable(descriptor, "source", plan)
        snapshot = acquirer.acquire(descriptor)
        self.assertEqual(snapshot.payload, data)
        self.assertEqual(sources.open_calls, 0)
        self.assertEqual(acquirer.cache_hits, 1)


class ResumableChunkRuntimeTests(unittest.TestCase):
    def test_vm_resumes_missing_artifact_on_second_run_and_only_then_executes_loader(self):
        registry = CapabilityRegistry()
        data = json.dumps(
            {"program_version": "vdnc.json-output/v1", "output": "2"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        impl = registry.register_artifact_implementation(
            "candidate",
            artifact_id="artifact:candidate",
            payload=data,
            loader_id="vdnc.json-output/v1",
            contract=MATH_CONTRACT,
            capability_id="tool.math",
        )
        descriptor = impl.artifacts[0]
        good = registry.artifacts.payloads.pop(descriptor.artifact_id)
        plan = ArtifactChunkPlan.from_bytes(descriptor, good, chunk_size=8)
        opens = []

        def ranged(offset):
            opens.append(offset)
            if len(opens) == 1:
                yield good[:17]
                raise ConnectionError("network down")
            yield good[offset:]

        registry.register_resumable_artifact_source_range(
            descriptor, plan, "source:candidate", ranged
        )
        program = TaskProgram.from_dict({
            "goal": "resumable runtime",
            "final_step": "probe",
            "steps": [{
                "id": "probe",
                "capability": "candidate",
                "fallback_capabilities": [],
                "capability_contract": MATH_CONTRACT.as_dict(),
                "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
                "implementation_manifests": [impl.as_dict()],
                "input": {"expression": "1 + 1"},
                "max_attempts": 1,
                "acceptance": [{"type": "equals", "value": "2"}],
            }],
        })
        with self.assertRaises(ExecutionFailed) as first:
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(first.exception.status, "artifact_acquisition_interrupted")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(report.final_output, "2")
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)
        self.assertEqual(opens, [0, 16])
        self.assertEqual(registry.artifact_acquirer.reused_verified_chunks, 2)
        self.assertEqual(registry.artifacts.resume_entries(), 0)


if __name__ == "__main__":
    unittest.main()
