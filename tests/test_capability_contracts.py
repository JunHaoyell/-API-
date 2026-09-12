import unittest

from vdnc_vm.capabilities import CapabilityError, CapabilityRegistry
from vdnc_vm.backends import DemoBackend
from vdnc_vm.compiler import SemanticCompiler
from vdnc_vm.contracts import (
    LITERAL_CONTRACT,
    TEXT_MODEL_CONTRACT,
    CapabilityContract,
    ContractError,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import ProgramError, TaskProgram


def strict_program(expected, primary="missing", fallbacks=None):
    return TaskProgram.from_dict({
        "goal": "strict contract",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": fallbacks or [],
            "capability_contract": expected.as_dict(),
            "max_attempts": 2,
            "acceptance": [{"type": "equals", "value": "ok"}],
        }],
    })


class CapabilityContractTests(unittest.TestCase):
    def test_semantic_compiler_attaches_contracts_to_every_builtin_step(self):
        program = SemanticCompiler(DemoBackend()).compile(
            "计算 12 乘以 7，并用一句中文说明结果"
        )
        self.assertTrue(program.steps)
        self.assertTrue(all(step.capability_contract is not None for step in program.steps))

    def test_fingerprint_is_canonical_and_sensitive_to_every_field(self):
        reordered = CapabilityContract.from_dict({
            "version": TEXT_MODEL_CONTRACT.version,
            "verifier_profile": TEXT_MODEL_CONTRACT.verifier_profile,
            "output_schema": TEXT_MODEL_CONTRACT.output_schema,
            "input_schema": TEXT_MODEL_CONTRACT.input_schema,
        })
        self.assertEqual(reordered.fingerprint, TEXT_MODEL_CONTRACT.fingerprint)
        for field in ("input_schema", "output_schema", "verifier_profile", "version"):
            changed = {**TEXT_MODEL_CONTRACT.as_dict(), field: "different/v9"}
            with self.subTest(field=field):
                self.assertNotEqual(
                    CapabilityContract.from_dict(changed).fingerprint,
                    TEXT_MODEL_CONTRACT.fingerprint,
                )

    def test_contract_descriptor_rejects_missing_empty_and_unknown_fields(self):
        invalid = [
            {},
            {**TEXT_MODEL_CONTRACT.as_dict(), "input_schema": ""},
            {**TEXT_MODEL_CONTRACT.as_dict(), "extra": "ignored?"},
            "text/v1",
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ContractError):
                CapabilityContract.from_dict(value)
        with self.assertRaises(ProgramError):
            TaskProgram.from_dict({
                "goal": "bad", "final_step": "x", "steps": [{
                    "id": "x", "capability": "x", "capability_contract": {},
                }],
            })

    def test_missing_primary_can_fall_back_to_matching_contract(self):
        registry = CapabilityRegistry()
        registry.register(
            "compatible", lambda step, context, feedback: "ok", TEXT_MODEL_CONTRACT
        )
        program = strict_program(TEXT_MODEL_CONTRACT, fallbacks=["compatible"])
        report = NeuralCapabilityVM(registry).run(program)
        step = report.steps["probe"]
        self.assertEqual(step.selected_capability, "compatible")
        self.assertEqual(step.selected_contract_fingerprint, TEXT_MODEL_CONTRACT.fingerprint)
        self.assertEqual([route.contract_status for route in step.routes],
                         ["unavailable", "verified"])
        self.assertEqual(step.attempts[0].contract_status, "verified")

    def test_mismatched_fallback_is_blocked_before_handler(self):
        registry = CapabilityRegistry()

        def unavailable(step, context, feedback):
            raise CapabilityError("temporarily unavailable")

        alternate_calls = []
        registry.register("primary", unavailable, TEXT_MODEL_CONTRACT)
        registry.register(
            "wrong-contract",
            lambda step, context, feedback: alternate_calls.append(1) or "ok",
            LITERAL_CONTRACT,
        )
        program = strict_program(
            TEXT_MODEL_CONTRACT, primary="primary", fallbacks=["wrong-contract"]
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(captured.exception.status, "capability_error")
        self.assertEqual(alternate_calls, [])
        self.assertEqual(
            [route.contract_status for route in captured.exception.step_report.routes],
            ["verified", "mismatch"],
        )

    def test_installed_capability_without_descriptor_is_blocked_in_strict_mode(self):
        registry = CapabilityRegistry()
        calls = []
        registry.register("opaque", lambda step, context, feedback: calls.append(1) or "ok")
        program = strict_program(TEXT_MODEL_CONTRACT, primary="opaque")
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(captured.exception.status, "capability_error")
        self.assertEqual(calls, [])
        self.assertEqual(
            captured.exception.step_report.routes[0].contract_status,
            "descriptor_missing",
        )


if __name__ == "__main__":
    unittest.main()
