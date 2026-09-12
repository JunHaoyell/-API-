import unittest

from vdnc_vm.backends import DemoBackend
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.compiler import SemanticCompiler
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS, CapabilityManifest, ManifestError
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram
from vdnc_vm.schema_validation import ExecutableSchemaRegistry, build_default_schema_registry


def manifest_program(primary="candidate", fallbacks=None):
    manifest = BUILTIN_MANIFESTS["tool.math"]
    return TaskProgram.from_dict({
        "goal": "manifest boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": fallbacks or [],
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": manifest.as_dict(),
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": "2"}],
        }],
    })


def mutated_math_input_registry():
    documents = build_default_schema_registry().schemas
    expression = documents["vdnc.math-expression/v1"]["properties"]["input"]["properties"]["expression"]
    expression.pop("minLength")
    registry = ExecutableSchemaRegistry()
    for schema_id, document in documents.items():
        registry.register(schema_id, document)
    return registry


class CapabilityManifestTests(unittest.TestCase):
    def test_manifest_digest_is_canonical_under_key_order(self):
        original = BUILTIN_MANIFESTS["tool.math"]
        data = original.as_dict()
        reordered = {
            "output_schema_sha256": data["output_schema_sha256"],
            "contract": {
                "version": data["contract"]["version"],
                "verifier_profile": data["contract"]["verifier_profile"],
                "output_schema": data["contract"]["output_schema"],
                "input_schema": data["contract"]["input_schema"],
            },
            "capability_id": data["capability_id"],
            "input_schema_sha256": data["input_schema_sha256"],
            "verifier_profile_sha256": data["verifier_profile_sha256"],
            "manifest_version": data["manifest_version"],
        }
        self.assertEqual(CapabilityManifest.from_dict(reordered).digest, original.digest)

    def test_manifest_parser_rejects_missing_unknown_bad_version_and_digest(self):
        base = BUILTIN_MANIFESTS["tool.math"].as_dict()
        invalid = []
        missing = dict(base); missing.pop("input_schema_sha256"); invalid.append(missing)
        unknown = dict(base); unknown["publisher"] = "unbound"; invalid.append(unknown)
        old = dict(base); old["manifest_version"] = "0"; invalid.append(old)
        bad = dict(base); bad["output_schema_sha256"] = "sha256:XYZ"; invalid.append(bad)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ManifestError):
                CapabilityManifest.from_dict(value)

    def test_manifest_binds_schema_contents_not_only_schema_ids(self):
        canonical = BUILTIN_MANIFESTS["tool.math"]
        changed = CapabilityManifest.from_contract(
            "tool.math", MATH_CONTRACT, mutated_math_input_registry()
        )
        self.assertEqual(changed.contract.fingerprint, canonical.contract.fingerprint)
        self.assertNotEqual(changed.input_schema_sha256, canonical.input_schema_sha256)
        self.assertNotEqual(changed.digest, canonical.digest)

    def test_semantic_compiler_attaches_manifests_to_builtin_steps(self):
        program = SemanticCompiler(DemoBackend()).compile(
            "计算 12 乘以 7，并用一句中文说明结果"
        )
        self.assertTrue(program.steps)
        self.assertTrue(all(step.capability_manifest is not None for step in program.steps))

    def test_manifest_contract_and_legacy_contract_are_consistent(self):
        program = manifest_program()
        step = program.steps[0]
        self.assertEqual(
            step.capability_contract.fingerprint,
            step.capability_manifest.contract.fingerprint,
        )

    def test_matching_manifest_allows_different_implementation_name(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "math.fast", lambda *_: calls.append("fast") or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        report = NeuralCapabilityVM(registry).run(manifest_program("math.fast"))
        step = report.steps["probe"]
        self.assertEqual(report.final_output, "2")
        self.assertEqual(calls, ["fast"])
        self.assertEqual(step.attempts[0].manifest_status, "verified")
        self.assertEqual(step.selected_manifest_digest, BUILTIN_MANIFESTS["tool.math"].digest)

    def test_wrong_capability_identity_is_blocked_before_handler(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate", lambda *_: calls.append(1) or "2",
            MATH_CONTRACT, capability_id="tool.not-math",
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(manifest_program())
        self.assertEqual(calls, [])
        self.assertEqual(captured.exception.step_report.routes[0].contract_status, "verified")
        self.assertEqual(captured.exception.step_report.routes[0].manifest_status, "mismatch")

    def test_same_schema_id_with_changed_contents_is_blocked_before_handler(self):
        calls = []
        registry = CapabilityRegistry(schemas=mutated_math_input_registry())
        registry.register(
            "candidate", lambda *_: calls.append(1) or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(manifest_program())
        self.assertEqual(calls, [])
        route = captured.exception.step_report.routes[0]
        self.assertEqual(route.contract_status, "verified")
        self.assertEqual(route.manifest_status, "mismatch")

    def test_live_schema_drift_is_detected_even_if_stored_manifest_matches(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate", lambda *_: calls.append(1) or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        # Simulate privileged in-process corruption after registration. Experiment
        # 023 blocks public-reference mutation; this checks defense in depth.
        registry.schemas._schemas["vdnc.math-expression/v1"]["properties"]["input"]["properties"]["expression"].pop("minLength")
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(manifest_program())
        self.assertEqual(calls, [])
        self.assertEqual(
            captured.exception.step_report.routes[0].manifest_status,
            "schema_binding_mismatch",
        )

    def test_fallback_skips_same_contract_wrong_manifest_then_runs_matching_one(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "wrong", lambda *_: calls.append("wrong") or "2",
            MATH_CONTRACT, capability_id="tool.not-math",
        )
        registry.register(
            "right", lambda *_: calls.append("right") or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        report = NeuralCapabilityVM(registry).run(
            manifest_program("missing", ["wrong", "right"])
        )
        self.assertEqual(calls, ["right"])
        self.assertEqual(
            [route.manifest_status for route in report.steps["probe"].routes],
            ["unavailable", "mismatch", "verified"],
        )
        self.assertEqual(report.steps["probe"].selected_capability, "right")


if __name__ == "__main__":
    unittest.main()
