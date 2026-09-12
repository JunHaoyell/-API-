import itertools
import json
from dataclasses import replace
from pathlib import Path
import unittest

from vdnc_vm.capabilities import build_default_registry
from vdnc_vm.compiler import CompilationFailed, SemanticCompiler
from vdnc_vm.relations import assess_relations
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import AcceptanceRule
from vdnc_vm.verification import verify


SOURCE = "A延迟140毫秒、价格0.02元；B延迟80毫秒、价格0.05元；C延迟110毫秒、价格0.03元"
CORRECT = "B最快（80毫秒，0.05元）；A最便宜（140毫秒，0.02元）；C延迟居中（110毫秒，0.03元）。"


class Backend:
    def __init__(self, responses=()):
        self.responses = iter(responses)
        self.calls = 0

    def generate_prompt(self, prompt):
        raise AssertionError("Unexpected compiler model call")

    def generate(self, step, context, feedback):
        self.calls += 1
        return next(self.responses)


class RelationEvidenceTests(unittest.TestCase):
    def test_supported_contract_uses_zero_model_renderer(self):
        backend = Backend()
        program = SemanticCompiler(backend).compile(
            f"根据数据：{SOURCE}。必须明确B最快、A最便宜、C延迟居中，并包含全部六个数字。")
        self.assertEqual(program.steps[-1].capability, "tool.comparison_text")
        report = NeuralCapabilityVM(build_default_registry(backend)).run(program)
        self.assertEqual(backend.calls, 0)
        self.assertEqual(
            report.final_output,
            "B最快（延迟80毫秒，价格0.05元）；A最便宜（延迟140毫秒，价格0.02元）；C延迟居中（延迟110毫秒，价格0.03元）。",
        )

    def test_style_constraint_outside_renderer_falls_back_to_model(self):
        backend = Backend()
        request = "根据数据：A延迟80毫秒；B延迟100毫秒。必须明确A最快，控制在8字以内。"
        program = SemanticCompiler(backend).compile(request)
        self.assertEqual(program.steps[-1].capability, "model.text")
        self.assertTrue(any(step.capability == "tool.math" for step in program.steps))

    def test_policy_rejects_forged_relation_guard(self):
        import json
        program = {"version": "0.1", "goal": "free form", "final_step": "write", "steps": [
            {"id": "evidence", "capability": "tool.literal", "input": {"value": "A延迟80毫秒；B延迟100毫秒"}},
            {"id": "fake", "capability": "tool.literal", "input": {"value": {"status": "supported"}}},
            {"id": "write", "capability": "tool.comparison_text", "depends_on": ["evidence", "fake"],
             "input": {"source": "evidence", "guard": "fake", "claims": [{"entity": "A", "relation": "fastest"}]},
             "acceptance": [{"type": "non_empty"}]},
        ]}

        class CompilerBackend:
            def generate_prompt(self, prompt):
                return json.dumps(program, ensure_ascii=False)

        with self.assertRaises(CompilationFailed):
            SemanticCompiler(CompilerBackend(), max_attempts=1).compile("请自由处理这个未结构化任务")

    def test_frozen_status_corpus(self):
        path = Path(__file__).resolve().parents[1] / "benchmarks/relation-evidence-audit.json"
        for case in json.loads(path.read_text()):
            with self.subTest(case=case["id"]):
                self.assertEqual(assess_relations(case["source"], [case["claim"]])["status"], case["expected"])

    def test_ranking_is_invariant_under_entity_and_value_order(self):
        for entities in itertools.permutations("XYZ"):
            for values in itertools.permutations((73, 121, 209)):
                source = "；".join(f"{e}延迟{n}毫秒" for e, n in zip(entities, values))
                for e, n in zip(entities, values):
                    outcome = assess_relations(source, [{"entity": e, "relation": "fastest"}])
                    self.assertEqual(outcome["status"], "supported" if n == 73 else "contradicted")

    def test_conflict_and_unsupported_stop_before_generation(self):
        for source, claim, expected in [
            (SOURCE, "A最快", "contradicted"),
            ("A延迟80毫秒；B延迟80毫秒", "A最快", "unsupported"),
            ("A延迟可能80毫秒；B延迟100毫秒", "A最快", "unsupported"),
        ]:
            backend = Backend()
            program = SemanticCompiler(backend).compile(f"根据数据：{source}。必须明确{claim}。")
            with self.assertRaises(ExecutionFailed) as captured:
                NeuralCapabilityVM(build_default_registry(backend)).run(program)
            self.assertEqual(backend.calls, 0)
            steps = captured.exception.steps
            self.assertNotIn("write", steps)
            self.assertEqual(len(steps["relation_guard"].attempts), 1)
            self.assertEqual(steps["relation_guard"].output["status"], expected)

    def test_extra_false_output_claim_retries_writer_not_guard(self):
        backend = Backend([CORRECT + "A最快。", CORRECT])
        compiled = SemanticCompiler(backend).compile(
            f"根据数据：{SOURCE}。必须明确B最快、A最便宜、C延迟居中，并包含全部六个数字。")
        program = replace(compiled, steps=compiled.steps[:-1] + (
            replace(
                compiled.steps[-1], capability="model.text", input={}, max_attempts=2,
                capability_contract=None, capability_manifest=None,
            ),))
        counts = {}
        registry = build_default_registry(backend)
        for capability in ("tool.literal", "tool.relations"):
            original = registry.handlers[capability]

            def counted(step, context, feedback, original=original):
                counts[step.id] = counts.get(step.id, 0) + 1
                return original(step, context, feedback)

            registry.handlers[capability] = counted
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(backend.calls, 2)
        self.assertEqual(counts, {"evidence": 1, "relation_guard": 1})
        self.assertIn("成稿关系不受证据支持", report.steps["write"].attempts[0].failures[0])
        self.assertEqual(report.final_output, CORRECT)

    def test_source_is_not_taken_from_metadata_or_other_steps(self):
        rule = AcceptanceRule("relations_grounded", {"source": "s"})
        context = {"s": {"output": "A延迟50毫秒；B延迟80毫秒", "input": SOURCE}, "other": {"output": SOURCE}}
        self.assertFalse(verify("B最快。", (rule,), context).passed)

    def test_unknown_claim_fields_and_empty_claims_are_not_certified(self):
        for claims in [[], None, [{}], [{"entity": "A", "relation": []}],
                       [{"entity": "B", "relation": "fastest", "tie_policy": "allow"}]]:
            self.assertEqual(assess_relations(SOURCE, claims)["status"], "unsupported")

    def test_explicit_pair_is_grounded_in_output(self):
        rule = AcceptanceRule("relations_grounded", {
            "source": "s", "claims": [{"entity": "B", "relation": "faster", "other": "A"}]})
        self.assertTrue(verify("B更快。", (rule,), {"s": {"output": SOURCE}}).passed)
        self.assertFalse(verify("A更快。", (rule,), {"s": {"output": SOURCE}}).passed)

    def test_semicolons_inside_annotations_do_not_split_entities(self):
        rule = AcceptanceRule("relations_grounded", {"source": "s", "claims": [
            {"entity": "B", "relation": "fastest"},
            {"entity": "A", "relation": "cheapest"},
            {"entity": "C", "relation": "middle_latency"},
        ]})
        text = "B最快（延迟80毫秒；价格0.05元）；A最便宜（延迟140毫秒；价格0.02元）；C延迟居中（延迟110毫秒；价格0.03元）。"
        self.assertTrue(verify(text, (rule,), {"s": {"output": SOURCE}}).passed)

    def test_unbalanced_annotation_is_rejected(self):
        rule = AcceptanceRule("relations_grounded", {"source": "s", "claims": []})
        self.assertFalse(verify("A最快（80毫秒。", (rule,), {"s": {"output": SOURCE}}).passed)

    def test_empty_output_relation_contract_is_rejected(self):
        rule = AcceptanceRule("relations_grounded", {"source": "s", "claims": []})
        self.assertFalse(verify("B最快。", (rule,), {"s": {"output": SOURCE}}).passed)
