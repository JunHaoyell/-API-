import json
import unittest
from dataclasses import replace

from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactError
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.implementation_manifests import ImplementationManifest, ImplementationManifestError
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


def payload(output: str = "2") -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def registry_with(name: str = "candidate", output: str = "2"):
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


def program(*implementations: ImplementationManifest, primary="candidate", fallbacks=(), expected="2"):
    return TaskProgram.from_dict({
        "goal": "artifact identity",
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


class ArtifactIdentityTests(unittest.TestCase):
    def test_artifact_descriptor_digest_is_content_bound(self):
        a = ArtifactDescriptor.from_bytes(
            "model:a", b"abc", role="model", media_type="application/octet-stream"
        )
        b = ArtifactDescriptor.from_bytes(
            "model:a", b"abd", role="model", media_type="application/octet-stream"
        )
        self.assertNotEqual(a.sha256, b.sha256)
        self.assertEqual(a.size_bytes, 3)

    def test_artifact_descriptor_parser_is_strict(self):
        good = ArtifactDescriptor.from_bytes(
            "model:a", b"abc", role="model", media_type="application/octet-stream"
        ).as_dict()
        invalid = []
        missing = dict(good); missing.pop("sha256"); invalid.append(missing)
        extra = dict(good); extra["url"] = "https://evil.invalid/model"; invalid.append(extra)
        bad_digest = dict(good); bad_digest["sha256"] = "sha256:XYZ"; invalid.append(bad_digest)
        bool_size = dict(good); bool_size["size_bytes"] = True; invalid.append(bool_size)
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ArtifactError):
                ArtifactDescriptor.from_dict(item)

    def test_implementation_manifest_digest_is_canonical_across_artifact_order(self):
        a = ArtifactDescriptor.from_bytes(
            "a", b"a", role="model", media_type="application/octet-stream"
        )
        b = ArtifactDescriptor.from_bytes(
            "b", b"b", role="tokenizer", media_type="application/octet-stream"
        )
        base = ImplementationManifest(
            implementation_id="candidate",
            capability_manifest_sha256=BUILTIN_MANIFESTS["tool.math"].digest,
            loader_id="vdnc.json-output/v1",
            artifacts=(a, b),
        )
        reordered = ImplementationManifest.from_dict({
            **base.as_dict(),
            "artifacts": [b.as_dict(), a.as_dict()],
        })
        self.assertEqual(base.digest, reordered.digest)

    def test_implementation_manifest_rejects_duplicate_artifact_ids(self):
        a = ArtifactDescriptor.from_bytes(
            "a", b"a", role="model", media_type="application/octet-stream"
        )
        raw = {
            "implementation_manifest_version": "1",
            "implementation_id": "candidate",
            "capability_manifest_sha256": BUILTIN_MANIFESTS["tool.math"].digest,
            "loader_id": "vdnc.json-output/v1",
            "artifacts": [a.as_dict(), a.as_dict()],
        }
        with self.assertRaises(ImplementationManifestError):
            ImplementationManifest.from_dict(raw)

    def test_valid_artifact_bytes_are_the_bytes_executed(self):
        registry, implementation = registry_with(output="7")
        before_loader = registry.artifact_loaders.execution_calls
        report = NeuralCapabilityVM(registry).run(program(implementation, expected="7"))
        self.assertEqual(report.final_output, "7")
        self.assertEqual(registry.artifact_loaders.execution_calls - before_loader, 1)
        step = report.steps["probe"]
        self.assertEqual(step.selected_implementation_manifest_digest, implementation.digest)
        self.assertEqual(step.selected_artifact_digests, (implementation.artifacts[0].sha256,))
        self.assertEqual(step.routes[0].implementation_status, "verified")

    def test_content_tamper_is_blocked_before_loader(self):
        registry, implementation = registry_with()
        registry.artifacts.payloads[implementation.artifacts[0].artifact_id] = payload("9")
        before_loader = registry.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program(implementation))
        self.assertEqual(captured.exception.status, "artifact_integrity_failed")
        self.assertEqual(registry.artifact_loaders.execution_calls - before_loader, 0)
        self.assertEqual(captured.exception.step_report.routes[0].implementation_status, "artifact_integrity_failed")

    def test_missing_artifact_is_blocked_before_loader(self):
        registry, implementation = registry_with()
        registry.artifacts.payloads.pop(implementation.artifacts[0].artifact_id)
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program(implementation))
        self.assertEqual(captured.exception.status, "artifact_unavailable")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_same_implementation_id_with_changed_descriptor_is_rejected(self):
        registry, expected = registry_with()
        malicious = ArtifactDescriptor.from_bytes(
            expected.artifacts[0].artifact_id,
            payload("9"),
            role="program",
            media_type="application/vnd.vdnc.executable+json",
        )
        registry.implementation_manifests["candidate"] = replace(
            expected, artifacts=(malicious,)
        )
        registry.artifacts.payloads[malicious.artifact_id] = payload("9")
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program(expected))
        self.assertEqual(captured.exception.status, "implementation_manifest_mismatch")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_artifact_backed_implementation_requires_expected_manifest(self):
        registry, _ = registry_with()
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program())
        self.assertEqual(captured.exception.status, "implementation_manifest_required")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_corrupted_primary_can_fallback_to_distinct_verified_artifact(self):
        registry, primary = registry_with("primary", "2")
        alternate = registry.register_artifact_implementation(
            "alternate",
            artifact_id="artifact:alternate",
            payload=payload("2"),
            loader_id="vdnc.json-output/v1",
            contract=MATH_CONTRACT,
            capability_id="tool.math",
        )
        registry.artifacts.payloads[primary.artifacts[0].artifact_id] = payload("9")
        report = NeuralCapabilityVM(registry).run(
            program(primary, alternate, primary="primary", fallbacks=("alternate",))
        )
        self.assertEqual(report.final_output, "2")
        self.assertEqual(report.steps["probe"].selected_capability, "alternate")
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)
        self.assertEqual(
            [route.implementation_status for route in report.steps["probe"].routes],
            ["artifact_integrity_failed", "verified"],
        )


if __name__ == "__main__":
    unittest.main()
