import unittest

from vdnc_vm.backends import DemoBackend
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.compiler import SemanticCompiler
from vdnc_vm.contracts import MATH_CONTRACT, RELATIONS_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import AcceptanceRule, TaskProgram
from vdnc_vm.verifier_profiles import (
    BUILTIN_VERIFIER_PROFILES,
    VerifierPolicyError,
    VerifierProfile,
    VerifierProfileError,
    build_default_verifier_registry,
)


def math_program(acceptance=None):
    return TaskProgram.from_dict({
        "goal": "verifier boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": "candidate",
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "input": {"expression": "1 + 1"},
            "max_attempts": 1,
            "acceptance": acceptance if acceptance is not None else [
                {"type": "equals", "value": "2"}
            ],
        }],
    })


def relation_program(acceptance, *, capability="candidate"):
    return TaskProgram.from_dict({
        "goal": "relation verifier boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": capability,
            "capability_contract": RELATIONS_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.relations"].as_dict(),
            "input": {
                "source": "evidence",
                "claims": [{"entity": "A", "relation": "fastest"}],
            },
            "max_attempts": 1,
            "acceptance": acceptance,
        }],
    })


class VerifierProfileTests(unittest.TestCase):
    def test_profile_digest_is_canonical(self):
        original = BUILTIN_VERIFIER_PROFILES["vdnc.relations-valid/v1"]
        data = original.as_dict()
        reordered = {
            "allowed_rule_types": data["allowed_rule_types"],
            "required_rule_types": data["required_rule_types"],
            "normalizer_id": data["normalizer_id"],
            "profile_id": data["profile_id"],
            "min_rules": data["min_rules"],
            "engine_id": data["engine_id"],
            "profile_version": data["profile_version"],
        }
        self.assertEqual(VerifierProfile.from_dict(reordered).digest, original.digest)

    def test_profile_parser_rejects_missing_unknown_bad_version_and_policy(self):
        base = BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"].as_dict()
        invalid = []
        missing = dict(base); missing.pop("engine_id"); invalid.append(missing)
        unknown = dict(base); unknown["callback"] = "trust-me"; invalid.append(unknown)
        old = dict(base); old["profile_version"] = "0"; invalid.append(old)
        bad_min = dict(base); bad_min["min_rules"] = True; invalid.append(bad_min)
        bad_rule = dict(base); bad_rule["allowed_rule_types"] = ["non_empty", "exec_shell"]; invalid.append(bad_rule)
        impossible = dict(base); impossible["required_rule_types"] = ["non_empty", "equals"]; impossible["min_rules"] = 1; invalid.append(impossible)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(VerifierProfileError):
                VerifierProfile.from_dict(value)

    def test_manifest_v2_binds_verifier_profile_digest(self):
        manifest = BUILTIN_MANIFESTS["tool.math"]
        expected = BUILTIN_VERIFIER_PROFILES[MATH_CONTRACT.verifier_profile].digest
        self.assertEqual(manifest.manifest_version, "2")
        self.assertEqual(manifest.verifier_profile_sha256, expected)

    def test_default_registry_requires_at_least_one_acceptance_rule(self):
        registry = build_default_verifier_registry()
        with self.assertRaises(VerifierPolicyError):
            registry.validate_rules("vdnc.acceptance/v1", ())

    def test_relations_profile_requires_relations_valid_rule(self):
        registry = build_default_verifier_registry()
        with self.assertRaises(VerifierPolicyError):
            registry.validate_rules(
                "vdnc.relations-valid/v1", (AcceptanceRule("non_empty"),)
            )

    def test_missing_acceptance_is_blocked_before_handler(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate", lambda *_: calls.append(1) or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(math_program([]))
        self.assertEqual(calls, [])
        self.assertEqual(captured.exception.status, "verifier_policy_failed")
        self.assertEqual(captured.exception.step_report.routes[0].verifier_status, "policy_failed")

    def test_relation_rule_substitution_is_blocked_before_handler(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate",
            lambda *_: calls.append(1) or {"status": "unsupported", "checks": []},
            RELATIONS_CONTRACT,
            capability_id="tool.relations",
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(
                relation_program([{"type": "non_empty"}])
            )
        self.assertEqual(calls, [])
        self.assertEqual(captured.exception.status, "verifier_policy_failed")
        self.assertEqual(captured.exception.step_report.routes[0].verifier_status, "policy_failed")

    def test_live_profile_removal_is_blocked_before_handler(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate", lambda *_: calls.append(1) or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        registry.verifiers.profiles.pop("vdnc.acceptance/v1")
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(math_program())
        self.assertEqual(calls, [])
        self.assertEqual(captured.exception.status, "verifier_unavailable")
        route = captured.exception.step_report.routes[0]
        self.assertEqual(route.manifest_status, "verifier_binding_mismatch")
        self.assertEqual(route.verifier_status, "verifier_unavailable")

    def test_same_id_weakened_profile_is_detected_by_digest_before_handler(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate", lambda *_: calls.append(1) or "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        registry.verifiers.profiles["vdnc.acceptance/v1"] = VerifierProfile(
            profile_id="vdnc.acceptance/v1", min_rules=0
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(math_program())
        self.assertEqual(calls, [])
        self.assertEqual(captured.exception.status, "verifier_binding_mismatch")
        route = captured.exception.step_report.routes[0]
        self.assertEqual(route.manifest_status, "verifier_binding_mismatch")
        self.assertEqual(route.verifier_status, "binding_mismatch")

    def test_valid_execution_must_call_bound_profile(self):
        registry = CapabilityRegistry()
        registry.register(
            "candidate", lambda *_: "2",
            MATH_CONTRACT, capability_id="tool.math",
        )
        before = registry.verifiers.evaluation_calls
        report = NeuralCapabilityVM(registry).run(math_program())
        self.assertEqual(report.final_output, "2")
        self.assertEqual(registry.verifiers.evaluation_calls - before, 1)
        attempt = report.steps["probe"].attempts[0]
        self.assertEqual(attempt.verifier_status, "verified")
        self.assertEqual(
            report.steps["probe"].selected_verifier_profile_digest,
            BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"].digest,
        )

    def test_relation_profile_semantics_reject_unsupported_output_after_handler(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register(
            "candidate",
            lambda *_: calls.append(1) or {
                "status": "unsupported", "checks": [], "reason": "insufficient evidence"
            },
            RELATIONS_CONTRACT,
            capability_id="tool.relations",
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(
                relation_program([{"type": "relations_valid"}])
            )
        self.assertEqual(calls, [1])
        self.assertEqual(registry.verifiers.evaluation_calls, 1)
        attempt = captured.exception.step_report.attempts[0]
        self.assertEqual(attempt.status, "unsupported")
        self.assertEqual(attempt.verifier_status, "verified")

    def test_semantic_compiler_outputs_profiles_that_pass_preflight(self):
        program = SemanticCompiler(DemoBackend()).compile(
            "计算 12 乘以 7，并用一句中文说明结果"
        )
        registry = CapabilityRegistry()
        # The compiler's builtin manifests should all reference installed profiles.
        for step in program.steps:
            self.assertIsNotNone(step.capability_manifest)
            profile_id = step.capability_contract.verifier_profile
            self.assertEqual(
                step.capability_manifest.verifier_profile_sha256,
                registry.verifiers.digest(profile_id),
            )


if __name__ == "__main__":
    unittest.main()
