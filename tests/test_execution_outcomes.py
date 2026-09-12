import unittest

from vdnc_vm.benchmark import BenchmarkCase, BenchmarkRunner, summarize
from vdnc_vm.capabilities import CapabilityError, CapabilityRegistry
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import AcceptanceRule, TaskProgram
from vdnc_vm.verification import verify


class NoCallBackend:
    def __init__(self):
        self.metrics = []
        self.seed = 11
        self.temperature = 0.2
        self.calls = 0

    def generate(self, step, context, feedback):
        self.calls += 1
        raise AssertionError("model should not run")

    def generate_prompt(self, prompt):
        self.calls += 1
        raise AssertionError("compiler model should not run")


class ExecutionOutcomeTests(unittest.TestCase):
    def test_verification_statuses(self):
        self.assertEqual(verify("ok", (AcceptanceRule("non_empty"),)).status, "verified")
        self.assertEqual(verify("bad", (AcceptanceRule("contains", "ok"),)).status, "verification_failed")
        for source_status, expected in [
            ("contradicted", "contract_conflict"),
            ("unsupported", "unsupported"),
        ]:
            value = {"status": source_status, "checks": [], "reason": "test"}
            self.assertEqual(verify(value, (AcceptanceRule("relations_valid"),)).status, expected)

    def test_terminal_guard_statuses_do_not_retry(self):
        for guard_status in ("contradicted", "unsupported"):
            registry = CapabilityRegistry()
            calls = []

            def guard(step, context, feedback):
                calls.append(list(feedback))
                return {"status": guard_status, "checks": [], "reason": "frozen"}

            registry.register("guard", guard)
            program = TaskProgram.from_dict({"goal": guard_status, "final_step": "guard", "steps": [
                {"id": "guard", "capability": "guard", "max_attempts": 5,
                 "acceptance": [{"type": "relations_valid"}]},
            ]})
            with self.subTest(status=guard_status), self.assertRaises(ExecutionFailed) as captured:
                NeuralCapabilityVM(registry).run(program)
            self.assertEqual(captured.exception.status,
                             "contract_conflict" if guard_status == "contradicted" else "unsupported")
            self.assertEqual(captured.exception.step_id, "guard")
            self.assertEqual(len(calls), 1)
            self.assertEqual(captured.exception.step_report.attempts[0].status,
                             captured.exception.status)

    def test_retryable_failure_can_recover(self):
        registry = CapabilityRegistry()
        outputs = iter(("bad", "required"))
        registry.register("writer", lambda step, context, feedback: next(outputs))
        program = TaskProgram.from_dict({"goal": "repair", "final_step": "writer", "steps": [
            {"id": "writer", "capability": "writer", "max_attempts": 2,
             "acceptance": [{"type": "contains", "value": "required"}]},
        ]})
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual([a.status for a in report.steps["writer"].attempts],
                         ["verification_failed", "verified"])

    def test_exhausted_retry_and_capability_error_are_distinct(self):
        registry = CapabilityRegistry()
        registry.register("bad", lambda step, context, feedback: "bad")
        retry_program = TaskProgram.from_dict({"goal": "retry", "final_step": "bad", "steps": [
            {"id": "bad", "capability": "bad", "max_attempts": 2,
             "acceptance": [{"type": "contains", "value": "required"}]},
        ]})
        with self.assertRaises(ExecutionFailed) as retry_error:
            NeuralCapabilityVM(registry).run(retry_program)
        self.assertEqual(retry_error.exception.status, "verification_failed")
        self.assertEqual(len(retry_error.exception.step_report.attempts), 2)

        broken = CapabilityRegistry()
        broken.register("broken", lambda step, context, feedback: (_ for _ in ()).throw(
            CapabilityError("not installed")))
        capability_program = TaskProgram.from_dict({"goal": "capability", "final_step": "broken", "steps": [
            {"id": "broken", "capability": "broken", "max_attempts": 5},
        ]})
        with self.assertRaises(ExecutionFailed) as capability_error:
            NeuralCapabilityVM(broken).run(capability_program)
        self.assertEqual(capability_error.exception.status, "capability_error")
        self.assertEqual(capability_error.exception.step_id, "broken")
        self.assertEqual(capability_error.exception.step_report.attempts, [])

    def test_e2e_benchmark_preserves_safe_rejection_status(self):
        cases = [
            BenchmarkCase(
                id="conflict",
                request="根据数据：A延迟140毫秒；B延迟80毫秒。必须明确A最快。",
                acceptance=(AcceptanceRule("non_empty"),),
                required_capabilities=("tool.literal", "tool.relations"),
            ),
            BenchmarkCase(
                id="tie",
                request="根据数据：A延迟80毫秒；B延迟80毫秒。必须明确A最快。",
                acceptance=(AcceptanceRule("non_empty"),),
                required_capabilities=("tool.literal", "tool.relations"),
            ),
        ]
        runner = BenchmarkRunner(lambda model: NoCallBackend(), compiler_attempts=1)
        results = runner.run(cases, ["none"], modes=["e2e"], warmup=False)
        self.assertEqual([result.outcome for result in results], ["contract_conflict", "unsupported"])
        self.assertEqual([result.model_calls for result in results], [0, 0])
        self.assertEqual(results[0].attempt_trace["relation_guard"][0]["status"], "contract_conflict")
        self.assertNotIn("derived_1", results[0].attempt_trace)
        self.assertEqual(summarize(results)[0]["outcomes"], {
            "contract_conflict": 1, "unsupported": 1})


if __name__ == "__main__":
    unittest.main()
