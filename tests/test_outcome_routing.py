import unittest

from vdnc_vm.benchmark import BenchmarkCase, BenchmarkRunner, summarize
from vdnc_vm.capabilities import CapabilityError, CapabilityRegistry
from vdnc_vm.compiler import CompilationFailed, SemanticCompiler
from vdnc_vm.router import OutcomeRouter
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import AcceptanceRule, ProgramError, TaskProgram


def one_step(primary, fallbacks, acceptance, max_attempts=2, input_value=None):
    step = {
        "id": "probe",
        "capability": primary,
        "fallback_capabilities": fallbacks,
        "max_attempts": max_attempts,
        "acceptance": acceptance,
    }
    if input_value is not None:
        step["input"] = input_value
    return TaskProgram.from_dict({
        "goal": "route",
        "final_step": "probe",
        "steps": [step],
    })


class OutcomeRoutingTests(unittest.TestCase):
    def test_policy_table(self):
        cases = [
            ("verified", True, True, "complete"),
            ("verification_failed", True, True, "retry"),
            ("verification_failed", False, True, "fallback"),
            ("verification_failed", False, False, "stop"),
            ("unsupported", True, True, "fallback"),
            ("unsupported", True, False, "stop"),
            ("capability_error", True, True, "fallback"),
            ("contract_conflict", True, True, "stop"),
            ("execution_error", True, True, "stop"),
            ("future_status", True, True, "stop"),
        ]
        for outcome, remaining, fallback, expected in cases:
            with self.subTest(outcome=outcome, remaining=remaining, fallback=fallback):
                self.assertEqual(
                    OutcomeRouter.decide(
                        outcome,
                        attempts_remaining=remaining,
                        fallback_available=fallback,
                    ).action,
                    expected,
                )

    def test_capability_error_falls_back_under_same_contract(self):
        registry = CapabilityRegistry()
        seen = []

        def missing(step, context, feedback):
            raise CapabilityError("not available")

        def alternate(step, context, feedback):
            seen.append((step.capability, step.acceptance, tuple(feedback)))
            return "required"

        registry.register("primary", missing)
        registry.register("alternate", alternate)
        program = one_step(
            "primary", ["alternate"], [{"type": "contains", "value": "required"}]
        )
        report = NeuralCapabilityVM(registry).run(program)
        step = report.steps["probe"]
        self.assertEqual(report.final_output, "required")
        self.assertEqual(step.selected_capability, "alternate")
        self.assertEqual([route.action for route in step.routes], ["fallback", "complete"])
        self.assertEqual(step.routes[0].next_capability, "alternate")
        self.assertEqual(step.attempts[0].capability, "alternate")
        self.assertIs(seen[0][1], program.steps[0].acceptance)
        self.assertIn("primary", seen[0][2][0])

    def test_unsupported_uses_alternate_verifier(self):
        registry = CapabilityRegistry()
        registry.register("strict", lambda step, context, feedback: {
            "status": "unsupported", "checks": [], "reason": "tie",
        })
        registry.register("tie-aware", lambda step, context, feedback: {
            "status": "supported",
            "checks": [{"status": "supported", "reason": "co-winner"}],
        })
        program = one_step(
            "strict", ["tie-aware"], [{"type": "relations_valid"}], max_attempts=5
        )
        report = NeuralCapabilityVM(registry).run(program)
        step = report.steps["probe"]
        self.assertEqual([attempt.capability for attempt in step.attempts],
                         ["strict", "tie-aware"])
        self.assertEqual([route.action for route in step.routes], ["fallback", "complete"])

    def test_verification_failure_retries_before_fallback(self):
        registry = CapabilityRegistry()
        calls = {"primary": 0, "alternate": 0}

        def primary(step, context, feedback):
            calls["primary"] += 1
            return "bad"

        def alternate(step, context, feedback):
            calls["alternate"] += 1
            return "required"

        registry.register("primary", primary)
        registry.register("alternate", alternate)
        program = one_step(
            "primary", ["alternate"], [{"type": "contains", "value": "required"}], 2
        )
        step = NeuralCapabilityVM(registry).run(program).steps["probe"]
        self.assertEqual(calls, {"primary": 2, "alternate": 1})
        self.assertEqual([route.action for route in step.routes],
                         ["retry", "fallback", "complete"])
        self.assertEqual([attempt.attempt for attempt in step.attempts], [1, 2, 3])

    def test_contract_conflict_cannot_be_bypassed(self):
        registry = CapabilityRegistry()
        alternate_calls = []
        registry.register("strict", lambda step, context, feedback: {
            "status": "contradicted", "checks": [], "reason": "facts disagree",
        })
        registry.register("alternate", lambda step, context, feedback: alternate_calls.append(1) or {
            "status": "supported", "checks": [{"status": "supported"}],
        })
        program = one_step(
            "strict", ["alternate"], [{"type": "relations_valid"}], max_attempts=5
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(captured.exception.status, "contract_conflict")
        self.assertEqual(alternate_calls, [])
        self.assertEqual([route.action for route in captured.exception.step_report.routes], ["stop"])

    def test_fallback_cannot_bypass_acceptance(self):
        registry = CapabilityRegistry()
        registry.register("primary", lambda step, context, feedback: (_ for _ in ()).throw(
            CapabilityError("missing")))
        registry.register("alternate", lambda step, context, feedback: "still bad")
        program = one_step(
            "primary", ["alternate"], [{"type": "contains", "value": "required"}], 2
        )
        with self.assertRaises(ExecutionFailed) as captured:
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(captured.exception.status, "verification_failed")
        self.assertEqual(len(captured.exception.step_report.attempts), 2)
        self.assertEqual([route.action for route in captured.exception.step_report.routes],
                         ["fallback", "retry", "stop"])

    def test_downstream_evidence_names_selected_capability(self):
        registry = CapabilityRegistry()
        registry.register("alternate", lambda step, context, feedback: "data")
        contexts = []
        registry.register("sink", lambda step, context, feedback: contexts.append(context) or "ok")
        program = TaskProgram.from_dict({
            "goal": "provenance", "final_step": "sink", "steps": [
                {"id": "source", "capability": "missing",
                 "fallback_capabilities": ["alternate"], "max_attempts": 1,
                 "acceptance": [{"type": "equals", "value": "data"}]},
                {"id": "sink", "capability": "sink", "depends_on": ["source"],
                 "acceptance": [{"type": "equals", "value": "ok"}]},
            ],
        })
        NeuralCapabilityVM(registry).run(program)
        self.assertEqual(contexts[0]["source"]["capability"], "alternate")
        self.assertEqual(contexts[0]["source"]["declared_capability"], "missing")

    def test_fallback_schema_is_bounded_and_unique(self):
        invalid_fallbacks = [
            "alternate",
            ["primary"],
            ["a", "a"],
            ["a", "b", "c", "d"],
            [""],
        ]
        for fallbacks in invalid_fallbacks:
            with self.subTest(fallbacks=fallbacks), self.assertRaises(ProgramError):
                one_step("primary", fallbacks, [])

    def test_compiler_policy_checks_every_fallback_capability(self):
        compiler = SemanticCompiler(backend=None)
        unsafe = one_step("model.text", ["tool.shell"], [{"type": "non_empty"}])
        with self.assertRaises(CompilationFailed):
            compiler._validate_policy(unsafe, "finish")

        incompatible = one_step(
            "model.text", ["tool.math"], [{"type": "non_empty"}], input_value={}
        )
        with self.assertRaises(CompilationFailed):
            compiler._validate_policy(incompatible, "finish")

    def test_benchmark_records_attempt_capability_and_route(self):
        class NoCallBackend:
            def __init__(self):
                self.metrics = []
                self.seed = 11
                self.temperature = 0.0

            def generate(self, step, context, feedback):
                raise AssertionError("model should not run")

        program = one_step(
            "not.installed", ["tool.literal"],
            [{"type": "equals", "value": "ok"}], 2, {"value": "ok"},
        )
        case = BenchmarkCase(
            id="fallback", request="fallback",
            acceptance=(AcceptanceRule("equals", "ok"),), program=program,
        )
        result = BenchmarkRunner(lambda model: NoCallBackend()).run(
            [case], ["none"], modes=["vdnc"], warmup=False,
        )[0]
        self.assertTrue(result.passed)
        self.assertEqual(result.capability_switches, 1)
        self.assertEqual(result.retries, 0)
        self.assertEqual(result.attempt_trace["probe"][0]["capability"], "tool.literal")
        self.assertEqual(result.route_trace["probe"][0], {
            "capability": "not.installed",
            "contract_status": "unavailable",
            "contract_fingerprint": None,
            "manifest_status": "unavailable",
            "manifest_digest": None,
            "input_schema_status": "legacy_unchecked",
            "output_schema_status": "legacy_unchecked",
            "outcome": "capability_error",
            "action": "fallback",
            "next_capability": "tool.literal",
            "reason": "当前能力不能完成同一契约",
        })
        self.assertEqual(summarize([result])[0]["capability_switches"], 1)


if __name__ == "__main__":
    unittest.main()
