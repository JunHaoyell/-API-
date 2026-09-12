import json
import unittest

from vdnc_vm.acquisition import (
    ArtifactAcquisitionIntegrityError,
    ArtifactAcquisitionInterruptedError,
    ArtifactSourceRegistry,
    ArtifactSourceUnavailableError,
    VerifiedArtifactAcquirer,
)
from vdnc_vm.artifacts import (
    ArtifactDescriptor,
    ArtifactIntegrityError,
    ArtifactStore,
    ArtifactUnavailableError,
)
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


def payload(output: str) -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def artifact(output: str = "2", artifact_id: str = "artifact:candidate"):
    data = payload(output)
    descriptor = ArtifactDescriptor.from_bytes(
        artifact_id,
        data,
        role="program",
        media_type="application/vnd.vdnc.executable+json",
    )
    return descriptor, data


def runtime_registry(name: str = "candidate", output: str = "2"):
    registry = CapabilityRegistry()
    implementation = registry.register_artifact_implementation(
        name,
        artifact_id=f"artifact:{name}",
        payload=payload(output),
        loader_id="vdnc.json-output/v1",
        contract=MATH_CONTRACT,
        capability_id="tool.math",
    )
    return registry, implementation


def program(*implementations, primary="candidate", fallbacks=(), expected="2"):
    return TaskProgram.from_dict({
        "goal": "verified acquisition",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": list(fallbacks),
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "implementation_manifests": [item.as_dict() for item in implementations],
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": expected}],
        }],
    })


class VerifiedAcquisitionUnitTests(unittest.TestCase):
    def test_staging_is_not_visible_to_snapshot(self):
        descriptor, data = artifact()
        store = ArtifactStore()
        token = store.begin_staging(descriptor)
        store.append_staging(token, data[:10])
        self.assertGreater(store.staged_size(token), 0)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)
        store.abort_staging(token)

    def test_commit_verifies_before_publication(self):
        descriptor, data = artifact()
        store = ArtifactStore()
        token = store.begin_staging(descriptor)
        store.append_staging(token, data[:-1])
        with self.assertRaises(ArtifactIntegrityError):
            store.commit_staging(token, descriptor)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)

    def test_failed_refresh_preserves_previous_committed_payload(self):
        descriptor, good = artifact("2")
        store = ArtifactStore()
        store.install(descriptor, good)
        sources = ArtifactSourceRegistry()
        sources.register_bytes("bad", payload("9"), chunk_size=5)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor, "bad")
        with self.assertRaises(ArtifactAcquisitionIntegrityError):
            acquirer.acquire(descriptor, force=True)
        self.assertEqual(store.snapshot(descriptor).payload, good)
        self.assertEqual(acquirer.commits, 0)
        self.assertEqual(acquirer.aborts, 1)

    def test_interrupted_transfer_aborts_staging_and_publishes_nothing(self):
        descriptor, data = artifact()
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()

        def interrupted():
            yield data[:8]
            raise ConnectionError("simulated disconnect")

        sources.register("source", interrupted)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor, "source")
        with self.assertRaises(ArtifactAcquisitionInterruptedError):
            acquirer.acquire(descriptor)
        self.assertFalse(store.staging)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)

    def test_wrong_same_size_payload_never_commits(self):
        descriptor, _ = artifact("2")
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source", payload("9"), chunk_size=7)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor, "source")
        with self.assertRaises(ArtifactAcquisitionIntegrityError):
            acquirer.acquire(descriptor)
        with self.assertRaises(ArtifactUnavailableError):
            store.snapshot(descriptor)

    def test_oversized_stream_fails_before_commit(self):
        descriptor, data = artifact("2")
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source", data + b"extra", chunk_size=8)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor, "source")
        with self.assertRaises(ArtifactAcquisitionIntegrityError):
            acquirer.acquire(descriptor)
        self.assertEqual(acquirer.commits, 0)
        self.assertFalse(store.payloads)

    def test_partial_transfer_remains_invisible_while_stream_is_open(self):
        descriptor, data = artifact("2")
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        visibility = []

        def probing_source():
            yield data[:8]
            try:
                store.snapshot(descriptor)
            except ArtifactUnavailableError:
                visibility.append("hidden")
            else:
                visibility.append("visible")
            yield data[8:]

        sources.register("source", probing_source)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor, "source")
        snapshot = acquirer.acquire(descriptor)
        self.assertEqual(visibility, ["hidden"])
        self.assertEqual(snapshot.payload, data)

    def test_valid_cache_hit_does_not_reopen_source(self):
        descriptor, data = artifact("2")
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source", data, chunk_size=4)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor, "source")
        acquirer.acquire(descriptor)
        opens = sources.open_calls
        acquirer.acquire(descriptor)
        self.assertEqual(sources.open_calls, opens)
        self.assertEqual(acquirer.cache_hits, 1)

    def test_locator_is_bound_to_content_identity_not_only_artifact_id(self):
        descriptor_a, data_a = artifact("2", "artifact:shared")
        descriptor_b, _ = artifact("9", "artifact:shared")
        store = ArtifactStore()
        sources = ArtifactSourceRegistry()
        sources.register_bytes("source-a", data_a)
        acquirer = VerifiedArtifactAcquirer(store, sources)
        acquirer.bind(descriptor_a, "source-a")
        with self.assertRaises(ArtifactSourceUnavailableError):
            acquirer.acquire(descriptor_b)


class VerifiedAcquisitionRuntimeTests(unittest.TestCase):
    def test_missing_artifact_is_transparently_acquired_then_executed(self):
        registry, implementation = runtime_registry(output="7")
        descriptor = implementation.artifacts[0]
        source_payload = registry.artifacts.payloads.pop(descriptor.artifact_id)
        registry.register_artifact_source_bytes(descriptor, "source:candidate", source_payload, chunk_size=6)
        report = NeuralCapabilityVM(registry).run(program(implementation, expected="7"))
        self.assertEqual(report.final_output, "7")
        self.assertEqual(registry.artifact_acquirer.acquisition_calls, 1)
        self.assertEqual(registry.artifact_acquirer.commits, 1)
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)
        self.assertEqual(report.steps["probe"].routes[0].implementation_status, "verified")

    def test_wrong_download_is_blocked_before_loader_and_not_committed(self):
        registry, implementation = runtime_registry()
        descriptor = implementation.artifacts[0]
        registry.artifacts.payloads.pop(descriptor.artifact_id)
        registry.register_artifact_source_bytes(descriptor, "source:candidate", payload("9"), chunk_size=5)
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program(implementation))
        self.assertEqual(captured.exception.status, "artifact_acquisition_integrity_failed")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)
        self.assertNotIn(descriptor.artifact_id, registry.artifacts.payloads)

    def test_interrupted_download_is_blocked_before_loader_and_not_committed(self):
        registry, implementation = runtime_registry()
        descriptor = implementation.artifacts[0]
        good = registry.artifacts.payloads.pop(descriptor.artifact_id)

        def interrupted():
            yield good[:7]
            raise OSError("network lost")

        registry.register_artifact_source_stream(descriptor, "source:candidate", interrupted)
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program(implementation))
        self.assertEqual(captured.exception.status, "artifact_acquisition_interrupted")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)
        self.assertFalse(registry.artifacts.staging)

    def test_corrupted_committed_cache_is_repaired_from_bound_source(self):
        registry, implementation = runtime_registry(output="2")
        descriptor = implementation.artifacts[0]
        good = registry.artifacts.payloads[descriptor.artifact_id]
        registry.register_artifact_source_bytes(descriptor, "source:candidate", good, chunk_size=5)
        registry.artifacts.payloads[descriptor.artifact_id] = payload("9")
        report = NeuralCapabilityVM(registry).run(program(implementation))
        self.assertEqual(report.final_output, "2")
        self.assertEqual(registry.artifacts.snapshot(descriptor).payload, good)
        self.assertEqual(registry.artifact_acquirer.commits, 1)

    def test_failed_primary_acquisition_can_fallback_to_other_bound_implementation(self):
        registry, primary = runtime_registry("primary", "2")
        alternate = registry.register_artifact_implementation(
            "alternate",
            artifact_id="artifact:alternate",
            payload=payload("2"),
            loader_id="vdnc.json-output/v1",
            contract=MATH_CONTRACT,
            capability_id="tool.math",
        )
        primary_descriptor = primary.artifacts[0]
        registry.artifacts.payloads.pop(primary_descriptor.artifact_id)
        registry.register_artifact_source_bytes(
            primary_descriptor, "source:primary", payload("9"), chunk_size=6
        )
        report = NeuralCapabilityVM(registry).run(
            program(primary, alternate, primary="primary", fallbacks=("alternate",))
        )
        self.assertEqual(report.final_output, "2")
        self.assertEqual(report.steps["probe"].selected_capability, "alternate")
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)
        self.assertEqual(
            [route.outcome for route in report.steps["probe"].routes],
            ["artifact_acquisition_integrity_failed", "verified"],
        )

    def test_valid_committed_cache_executes_without_network_open(self):
        registry, implementation = runtime_registry()
        descriptor = implementation.artifacts[0]
        registry.register_artifact_source_bytes(
            descriptor, "source:candidate", registry.artifacts.payloads[descriptor.artifact_id]
        )
        report = NeuralCapabilityVM(registry).run(program(implementation))
        self.assertEqual(report.final_output, "2")
        self.assertEqual(registry.artifact_sources.open_calls, 0)
        self.assertEqual(registry.artifact_acquirer.acquisition_calls, 0)


if __name__ == "__main__":
    unittest.main()
