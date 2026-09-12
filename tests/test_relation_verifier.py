import itertools
import json
from pathlib import Path
import unittest

from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.runtime import NeuralCapabilityVM
from vdnc_vm.schema import AcceptanceRule, TaskProgram
from vdnc_vm.verification import verify


class RelationVerifierTests(unittest.TestCase):
    def test_frozen_supported_corpus(self):
        path = Path(__file__).resolve().parents[1] / "benchmarks/relation-verifier-audit.json"
        for case in json.loads(path.read_text()):
            if case["category"] != "relation":
                continue
            with self.subTest(case=case["id"]):
                rules = tuple(AcceptanceRule(**r) for r in case["rules"])
                self.assertEqual(verify(case["text"], rules).passed, case["expected"])

    def test_subject_and_negation_metamorphisms(self):
        for subject, other in itertools.permutations("ABCXYZ", 2):
            rules = (AcceptanceRule("relation_claim", {"entity": subject, "relation": "cheapest"}),)
            for text, expected in [
                (f"{subject}最便宜；{other}最快。", True),
                (f"{subject}最快，{other}最便宜。", False),
                (f"{subject}不是最便宜。", False),
                (f"{subject}最便宜（并非事实）。", False),
                (f"{subject}最便宜；{subject}可能最便宜。", False),
            ]:
                with self.subTest(text=text):
                    self.assertEqual(verify(text, rules).passed, expected)

    def test_contradiction_and_malformed_contract_fail_closed(self):
        rules = (AcceptanceRule("relation_claim", {"entity": "A", "relation": "fastest"}),)
        self.assertFalse(verify("A最快；A最慢。", rules).passed)
        malformed = (AcceptanceRule("relation_claim", {"entity": "A", "relation": []}),)
        self.assertFalse(verify("A最快。", malformed).passed)

    def test_unrecognized_truth_is_not_certified(self):
        rules = (AcceptanceRule("relation_claim", {"entity": "A", "relation": "cheapest"}),)
        result = verify("价格方面最便宜的是A。", rules)
        self.assertFalse(result.passed)
        self.assertIn("受支持语法", result.failures[0])

    def test_rejected_claim_triggers_only_writer_retry(self):
        calls = {"source": 0, "writer": 0}
        feedback_seen = []
        registry = CapabilityRegistry()

        def source(step, context, feedback):
            calls["source"] += 1
            return "A价格0.02元；B价格0.05元"

        def writer(step, context, feedback):
            calls["writer"] += 1
            feedback_seen.append(feedback)
            return "A不是最便宜。" if not feedback else "A最便宜（价格0.02元）。"

        registry.register("tool.literal", source)
        registry.register("model.text", writer)
        program = TaskProgram.from_dict({"goal": "relation retry", "final_step": "write", "steps": [
            {"id": "evidence", "capability": "tool.literal", "acceptance": [{"type": "non_empty"}]},
            {"id": "write", "capability": "model.text", "depends_on": ["evidence"],
             "acceptance": [{"type": "relation_claim", "value": {"entity": "A", "relation": "cheapest"}},
                            {"type": "numbers_grounded"}]},
        ]})
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(calls, {"source": 1, "writer": 2})
        self.assertFalse(report.steps["write"].attempts[0].passed)
        self.assertTrue(report.steps["write"].attempts[1].passed)
        self.assertIn("关系未验证", feedback_seen[1][0])


if __name__ == "__main__":
    unittest.main()
