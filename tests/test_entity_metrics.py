import itertools
import json
from dataclasses import replace
from pathlib import Path
import unittest

from vdnc_vm.capabilities import build_default_registry
from vdnc_vm.compiler import SemanticCompiler
from vdnc_vm.runtime import NeuralCapabilityVM
from vdnc_vm.schema import AcceptanceRule
from vdnc_vm.verification import verify


REQUEST = (
    "用两句话以内比较数据：A响应140毫秒、价格0.02元；B响应80毫秒、价格0.05元；"
    "C响应110毫秒、价格0.03元。结论需指出B响应最快、A价格最低、C响应居中，六个数值都要保留。"
)
CORRECT = "B最快（响应80毫秒，价格0.05元）；A最便宜（响应140毫秒，价格0.02元）；C延迟居中（响应110毫秒，价格0.03元）。"


class NoCompilerModel:
    def generate_prompt(self, prompt):
        raise AssertionError("Comparison must compile without a model")


class EntityMetricTests(unittest.TestCase):
    def test_frozen_binding_corpus(self):
        path = Path(__file__).resolve().parents[1] / "benchmarks/entity-metric-audit.json"
        for case in json.loads(path.read_text()):
            with self.subTest(case=case["id"]):
                rule = AcceptanceRule("entity_metrics_grounded", {
                    "source": "source", "require_all": case["require_all"]})
                self.assertEqual(verify(case["text"], (rule,), case["evidence"]).passed, case["expected"])

    def test_entity_and_value_permutations(self):
        for entities in itertools.permutations("XYZ"):
            for times in itertools.permutations((73, 121, 209)):
                evidence = {"s": {"output": "；".join(f"{e}延迟{n}毫秒" for e, n in zip(entities, times))}}
                rule = AcceptanceRule("entity_metrics_grounded", {"source": "s", "require_all": True})
                good = "；".join(f"{e}最快（{n}毫秒）" for e, n in zip(entities, times))
                swapped = "；".join(f"{e}最快（{n}毫秒）" for e, n in zip(entities, times[1:] + times[:1]))
                # This rule verifies numeric binding, not the truth of 'fastest'.
                self.assertTrue(verify(good, (rule,), evidence).passed)
                self.assertFalse(verify(swapped, (rule,), evidence).passed)

    def test_compiled_contract_allows_quantity_conversion(self):
        program = SemanticCompiler(NoCompilerModel()).compile(REQUEST)
        final = program.steps[-1]
        source = {"evidence": {"output": program.steps[0].input["value"]}}
        self.assertTrue(verify(CORRECT.replace("140毫秒", "0.14秒"), final.acceptance, source).passed)
        self.assertFalse(verify(CORRECT.replace("140毫秒", "140秒"), final.acceptance, source).passed)
        self.assertFalse(verify(CORRECT.replace("，价格0.02元", ""), final.acceptance, source).passed)

    def test_unknown_source_and_bad_rule_fail_closed(self):
        for value in [{"source": "missing"}, {"source": []}, {"source": "s", "require_all": "yes"}]:
            self.assertFalse(verify(CORRECT, (AcceptanceRule("entity_metrics_grounded", value),), {}).passed)

    def test_per_call_scope_must_not_disappear(self):
        rule = AcceptanceRule("entity_metrics_grounded", {"source": "s", "require_all": True})
        evidence = {"s": {"output": "A每次成本0.04元"}}
        self.assertTrue(verify("A最便宜（每次成本0.04元）。", (rule,), evidence).passed)
        self.assertTrue(verify("A最便宜（0.04元/次）。", (rule,), evidence).passed)
        self.assertFalse(verify("A最便宜（成本0.04元）。", (rule,), evidence).passed)

    def test_unit_conversion_does_not_round_long_decimals(self):
        rule = AcceptanceRule("entity_metrics_grounded", {"source": "s", "require_all": True})
        evidence = {"s": {"output": "A延迟123456789012345678901234567890毫秒"}}
        self.assertTrue(verify("A最快（123456789012345678901234567.890秒）。", (rule,), evidence).passed)

    def test_binding_failure_retries_only_writer(self):
        class Backend:
            def __init__(self):
                self.feedback = []

            def generate(self, step, context, feedback):
                self.feedback.append(feedback)
                return CORRECT if feedback else CORRECT.replace("140毫秒", "80毫秒")

        backend = Backend()
        registry = build_default_registry(backend)
        source_calls = []
        original = registry.handlers["tool.literal"]

        def counted_source(step, context, feedback):
            source_calls.append(step.id)
            return original(step, context, feedback)

        registry.handlers["tool.literal"] = counted_source
        compiled = SemanticCompiler(NoCompilerModel()).compile(REQUEST)
        program = replace(compiled, steps=compiled.steps[:-1] + (
            replace(
                compiled.steps[-1], capability="model.text", input={}, max_attempts=2,
                capability_contract=None, capability_manifest=None,
            ),))
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(source_calls, ["evidence"])
        self.assertEqual(len(backend.feedback), 2)
        self.assertIn("实体数值绑定不符：A/latency", backend.feedback[1][0])
        self.assertEqual([a.passed for a in report.steps["write"].attempts], [False, True])


if __name__ == "__main__":
    unittest.main()
