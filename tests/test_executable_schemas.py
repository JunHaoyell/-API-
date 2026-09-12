import unittest

from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT, TEXT_MODEL_CONTRACT, CapabilityContract
from vdnc_vm.router import OutcomeRouter
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram
from vdnc_vm.schema_validation import (
    ExecutableSchemaRegistry,
    SchemaUnavailableError,
    SchemaValidationError,
    BUILTIN_EXECUTABLE_SCHEMAS,
    build_default_schema_registry,
)


def program(contract, primary, fallbacks=None, input_value=None, expected="ok"):
    return TaskProgram.from_dict({
        "goal": "schema boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": primary,
            "fallback_capabilities": fallbacks or [],
            "capability_contract": contract.as_dict(),
            "input": input_value or {},
            "max_attempts": 3,
            "acceptance": [{"type": "equals", "value": expected}],
        }],
    })


class ExecutableSchemaTests(unittest.TestCase):
    def test_validator_reports_nested_paths_and_unknown_schema(self):
        schemas = build_default_schema_registry()
        with self.assertRaises(SchemaValidationError) as captured:
            schemas.validate("vdnc.math-expression/v1", {
                "instruction": "calculate",
                "input": {"expression": 42},
                "context": {},
                "feedback": [],
            })
        self.assertEqual(captured.exception.issues[0].path, "$.input.expression")
        with self.assertRaises(SchemaUnavailableError):
            schemas.validate("missing/v1", {})

    def test_schema_registration_rejects_unknown_keywords(self):
        schemas = ExecutableSchemaRegistry()
        with self.assertRaises(ValueError):
            schemas.register("unsafe/v1", {"type": "string", "const": "ok"})

    def test_bad_input_stops_before_primary_and_fallback_handlers(self):
        registry = CapabilityRegistry()
        calls = []
        registry.register("primary", lambda *_: calls.append("primary") or "ok", MATH_CONTRACT)
        registry.register("fallback", lambda *_: calls.append("fallback") or "ok", MATH_CONTRACT)
        task = program(
            MATH_CONTRACT, "primary", ["fallback"], {"expression": 42}
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(task)
        self.assertEqual(captured.exception.status, "input_schema_failed")
        self.assertEqual(calls, [])
        step = captured.exception.step_report
        self.assertEqual(step.attempts, [])
        self.assertEqual(step.routes[0].action, "stop")
        self.assertEqual(step.routes[0].input_schema_status, "invalid")
        self.assertEqual(step.routes[0].output_schema_status, "not_checked")

    def test_bad_output_falls_back_without_retrying_broken_handler(self):
        registry = CapabilityRegistry()
        calls = {"broken": 0, "compatible": 0}

        def broken(*_):
            calls["broken"] += 1
            return {"not": "text"}

        def compatible(*_):
            calls["compatible"] += 1
            return "ok"

        registry.register("broken", broken, TEXT_MODEL_CONTRACT)
        registry.register("compatible", compatible, TEXT_MODEL_CONTRACT)
        result = NeuralCapabilityVM(registry).run(
            program(TEXT_MODEL_CONTRACT, "broken", ["compatible"])
        )
        step = result.steps["probe"]
        self.assertEqual(result.final_output, "ok")
        self.assertEqual(calls, {"broken": 1, "compatible": 1})
        self.assertEqual([attempt.status for attempt in step.attempts],
                         ["output_schema_failed", "verified"])
        self.assertEqual([route.action for route in step.routes], ["fallback", "complete"])
        self.assertEqual(step.attempts[0].input_schema_status, "valid")
        self.assertEqual(step.attempts[0].output_schema_status, "invalid")
        self.assertEqual(step.attempts[1].output_schema_status, "valid")

    def test_bad_output_without_fallback_is_a_distinct_terminal_outcome(self):
        registry = CapabilityRegistry()
        registry.register("broken", lambda *_: [], TEXT_MODEL_CONTRACT)
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(
                program(TEXT_MODEL_CONTRACT, "broken")
            )
        self.assertEqual(captured.exception.status, "output_schema_failed")
        self.assertEqual(captured.exception.step_report.attempts[0].output, [])

    def test_unknown_executable_schema_is_fail_closed(self):
        contract = CapabilityContract(
            input_schema="custom.missing-input/v1",
            output_schema="vdnc.text-candidate/v1",
            verifier_profile="vdnc.acceptance/v1",
        )
        registry = CapabilityRegistry()
        calls = []
        registry.register("custom", lambda *_: calls.append(1) or "ok", contract)
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program(contract, "custom"))
        self.assertEqual(captured.exception.status, "schema_unavailable")
        self.assertEqual(calls, [])
        self.assertEqual(captured.exception.step_report.routes[0].input_schema_status,
                         "unavailable")

    def test_custom_schema_can_be_installed_explicitly(self):
        contract = CapabilityContract(
            input_schema="custom.input/v1",
            output_schema="custom.output/v1",
            verifier_profile="vdnc.acceptance/v1",
        )
        schemas = ExecutableSchemaRegistry()
        schemas.register("custom.input/v1", {
            "type": "object",
            "required": ["input"],
            "properties": {"input": {"type": "object"}},
        })
        schemas.register("custom.output/v1", {"type": "string", "enum": ["ok"]})
        registry = CapabilityRegistry(schemas=schemas)
        registry.register("custom", lambda *_: "ok", contract)
        step = NeuralCapabilityVM(registry).run(program(contract, "custom")).steps["probe"]
        self.assertEqual(step.attempts[0].input_schema_status, "valid")
        self.assertEqual(step.attempts[0].output_schema_status, "valid")

    def test_registration_is_immune_to_external_mutation(self):
        schemas = ExecutableSchemaRegistry()
        document = {"type": "string", "enum": ["ok"]}
        schemas.register("immutable/v1", document)
        document["enum"].append("evil")
        with self.assertRaises(SchemaValidationError):
            schemas.validate("immutable/v1", "evil")

        exposed = schemas.schemas
        exposed["immutable/v1"].clear()
        with self.assertRaises(SchemaValidationError):
            schemas.validate("immutable/v1", "evil")

    def test_public_builtin_snapshot_cannot_poison_future_default_registries(self):
        original = BUILTIN_EXECUTABLE_SCHEMAS["vdnc.text-candidate/v1"].copy()
        try:
            BUILTIN_EXECUTABLE_SCHEMAS["vdnc.text-candidate/v1"].clear()
            fresh = build_default_schema_registry()
            with self.assertRaises(SchemaValidationError):
                fresh.validate("vdnc.text-candidate/v1", {"not": "text"})
        finally:
            BUILTIN_EXECUTABLE_SCHEMAS["vdnc.text-candidate/v1"].clear()
            BUILTIN_EXECUTABLE_SCHEMAS["vdnc.text-candidate/v1"].update(original)

    def test_default_registries_do_not_share_mutable_schema_documents(self):
        first = build_default_schema_registry()
        second = build_default_schema_registry()
        snapshot = first.schemas
        snapshot["vdnc.text-candidate/v1"].clear()
        with self.assertRaises(SchemaValidationError):
            first.validate("vdnc.text-candidate/v1", {"not": "text"})
        with self.assertRaises(SchemaValidationError):
            second.validate("vdnc.text-candidate/v1", {"not": "text"})

    def test_schema_registration_rejects_inapplicable_keywords(self):
        schemas = ExecutableSchemaRegistry()
        invalid = [
            {"type": "string", "required": ["secret"]},
            {"type": "string", "properties": {"secret": {"type": "string"}}},
            {"type": "object", "minLength": 1},
            {"type": "array", "pattern": "x"},
            {"properties": {"x": {"type": "string"}}},
        ]
        for index, document in enumerate(invalid):
            with self.subTest(document=document), self.assertRaises(ValueError):
                schemas.register(f"invalid-{index}/v1", document)

    def test_enum_uses_json_type_semantics_for_booleans_and_numbers(self):
        schemas = ExecutableSchemaRegistry()
        schemas.register("enum/v1", {"enum": [1]})
        schemas.validate("enum/v1", 1)
        schemas.validate("enum/v1", 1.0)
        with self.assertRaises(SchemaValidationError):
            schemas.validate("enum/v1", True)

    def test_schema_digest_is_canonical_and_stable(self):
        left = ExecutableSchemaRegistry()
        right = ExecutableSchemaRegistry()
        left.register("x/v1", {"type": "object", "properties": {"b": {"type": "string"}, "a": {"type": "integer"}}})
        right.register("x/v1", {"properties": {"a": {"type": "integer"}, "b": {"type": "string"}}, "type": "object"})
        self.assertEqual(left.digest("x/v1"), right.digest("x/v1"))

    def test_router_treats_input_and_missing_schema_as_terminal(self):
        for status in ("input_schema_failed", "schema_unavailable"):
            with self.subTest(status=status):
                self.assertEqual(
                    OutcomeRouter.decide(
                        status, attempts_remaining=True, fallback_available=True
                    ).action,
                    "stop",
                )
        self.assertEqual(
            OutcomeRouter.decide(
                "output_schema_failed", attempts_remaining=True, fallback_available=True
            ).action,
            "fallback",
        )


if __name__ == "__main__":
    unittest.main()
