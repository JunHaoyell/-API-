import unittest
from io import BytesIO
from pathlib import Path
from urllib import error

from vdnc_vm.backends import ModelCallMetrics, OllamaBackend
from vdnc_vm.benchmark import BenchmarkCase, BenchmarkRunner, load_cases, summarize
from vdnc_vm.capabilities import CapabilityRegistry, build_default_registry
from vdnc_vm.compiler import CompilationFailed, SemanticCompiler
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.router import ContractRiskRouter, DifficultyRouter, RequestRiskRouter
from vdnc_vm.schema import ProgramError, TaskProgram
from vdnc_vm.schema import AcceptanceRule
from vdnc_vm.verification import normalize_for_rules, verify


class StubBackend:
    def generate(self, step, context, feedback):
        return "结果是 " + context[step.depends_on[0]]["output"]


class RepairingBackend:
    def __init__(self):
        self.feedback = []

    def generate(self, step, context, feedback):
        del step, context
        self.feedback.append(list(feedback))
        return "已修复并包含目标" if feedback else "首次错误"


class CompilerStubBackend:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.prompts = []

    def generate_prompt(self, prompt):
        self.prompts.append(prompt)
        return next(self.responses)


class BenchmarkStubBackend:
    def __init__(self):
        self.metrics = []

    def generate_prompt(self, prompt):
        del prompt
        self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
        return "25 乘以 4 等于 100。"

    def generate(self, step, context, feedback):
        del step, context, feedback
        return self.generate_prompt("")


class NeuralCapabilityVMTests(unittest.TestCase):
    def test_dependency_result_reaches_model_and_is_verified(self):
        program = TaskProgram.from_dict(
            {
                "goal": "calculate and explain",
                "final_step": "explain",
                "steps": [
                    {
                        "id": "calculate",
                        "capability": "tool.math",
                        "input": {"expression": "6 * 7"},
                        "acceptance": [{"type": "equals", "value": "42"}],
                    },
                    {
                        "id": "explain",
                        "capability": "model.text",
                        "depends_on": ["calculate"],
                        "acceptance": [{"type": "contains", "value": "42"}],
                    },
                ],
            }
        )
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "结果是 42")

    def test_failed_step_is_repaired_without_rerunning_dependency(self):
        calls = {"dependency": 0}
        registry = CapabilityRegistry()
        repairing_backend = RepairingBackend()

        def dependency(step, context, feedback):
            del step, context, feedback
            calls["dependency"] += 1
            return "stable"

        registry.register("test.dependency", dependency)
        registry.register("model.text", repairing_backend.generate)
        program = TaskProgram.from_dict(
            {
                "goal": "repair only the failed step",
                "final_step": "worker",
                "steps": [
                    {"id": "source", "capability": "test.dependency"},
                    {
                        "id": "worker",
                        "capability": "model.text",
                        "depends_on": ["source"],
                        "max_attempts": 2,
                        "acceptance": [{"type": "contains", "value": "目标"}],
                    },
                ],
            }
        )
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(calls["dependency"], 1)
        self.assertEqual(len(report.steps["worker"].attempts), 2)
        self.assertIn("上次输出：首次错误", repairing_backend.feedback[1])

    def test_vm_can_seed_final_step_with_external_candidate_feedback(self):
        captured = []

        class SeededBackend:
            def generate(self, step, context, feedback):
                del step, context
                captured.append(list(feedback))
                return "已包含目标"

        program = TaskProgram.from_dict(
            {
                "goal": "seed repair",
                "final_step": "write",
                "steps": [
                    {
                        "id": "write",
                        "capability": "model.text",
                        "acceptance": [{"type": "contains", "value": "目标"}],
                    }
                ],
            }
        )
        report = NeuralCapabilityVM(build_default_registry(SeededBackend())).run(
            program,
            initial_feedback={"write": ["缺少目标", "待修复候选：旧文本"]},
        )
        self.assertEqual(report.final_output, "已包含目标")
        self.assertEqual(captured[0], ["缺少目标", "待修复候选：旧文本"])

    def test_dependency_context_contains_verified_provenance(self):
        captured = {}

        class CapturingBackend:
            def generate(self, step, context, feedback):
                del step, feedback
                captured.update(context)
                return "result 42"

        program = TaskProgram.from_dict(
            {
                "goal": "preserve evidence",
                "final_step": "explain",
                "steps": [
                    {
                        "id": "calculate",
                        "capability": "tool.math",
                        "input": {"expression": "6 * 7"},
                        "acceptance": [{"type": "equals", "value": "42"}],
                    },
                    {
                        "id": "explain",
                        "capability": "model.text",
                        "depends_on": ["calculate"],
                        "acceptance": [{"type": "contains", "value": "42"}],
                    },
                ],
            }
        )
        NeuralCapabilityVM(build_default_registry(CapturingBackend())).run(program)

        evidence = captured["calculate"]
        self.assertEqual(evidence["input"]["expression"], "6 * 7")
        self.assertEqual(evidence["output"], "42")
        self.assertTrue(evidence["verification"]["passed"])
        self.assertEqual(evidence["verification"]["attempts"], 1)

    def test_cycle_is_rejected(self):
        with self.assertRaises(ProgramError):
            TaskProgram.from_dict(
                {
                    "goal": "cycle",
                    "final_step": "a",
                    "steps": [
                        {"id": "a", "capability": "x", "depends_on": ["b"]},
                        {"id": "b", "capability": "x", "depends_on": ["a"]},
                    ],
                }
            )

    def test_retry_budget_failure_is_reported(self):
        registry = CapabilityRegistry()
        registry.register("always.bad", lambda step, context, feedback: "bad")
        program = TaskProgram.from_dict(
            {
                "goal": "fail",
                "final_step": "bad",
                "steps": [
                    {
                        "id": "bad",
                        "capability": "always.bad",
                        "max_attempts": 2,
                        "acceptance": [{"type": "contains", "value": "good"}],
                    }
                ],
            }
        )
        with self.assertRaises(ExecutionFailed) as raised:
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(len(raised.exception.steps["bad"].attempts), 2)

    def test_ollama_404_detail_is_preserved(self):
        response = error.HTTPError(
            url="http://127.0.0.1:11434/api/generate",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=BytesIO(b'{"error":"model qwen3:4b not found"}'),
        )
        detail = OllamaBackend._http_error_detail(response)
        response.close()
        self.assertEqual(detail, "model qwen3:4b not found")

    def test_model_prompt_includes_acceptance_contract(self):
        program = TaskProgram.from_dict(
            {
                "goal": "contract",
                "final_step": "write",
                "steps": [
                    {
                        "id": "write",
                        "capability": "model.text",
                        "instruction": "只写一句话",
                        "acceptance": [
                            {"type": "max_sentences", "value": 1},
                            {"type": "contains", "value": "完成"},
                        ],
                    }
                ],
            }
        )
        prompt = OllamaBackend._build_prompt(program.steps[0], {}, [])
        self.assertIn("验收约束", prompt)
        self.assertIn('"max_sentences"', prompt)
        self.assertIn('"完成"', prompt)

    def test_evidence_verifier_rejects_new_numbers(self):
        rules = (AcceptanceRule(type="numbers_grounded"),)
        evidence = {
            "calculation": {
                "input": {"expression": "144 / 12"},
                "output": "12.0",
                "verification": {"passed": True},
            }
        }
        accepted = verify("144 除以 12 等于 12。", rules, evidence)
        rejected = verify("144 除以 12 等于 12，置信度为 99%。", rules, evidence)
        self.assertTrue(accepted.passed)
        self.assertFalse(rejected.passed)
        self.assertIn("99", rejected.failures[0])

    def test_evidence_verifier_normalizes_chinese_and_unicode_minus(self):
        rules = (AcceptanceRule(type="numbers_grounded"),)
        evidence = {"temperature": {"output": "-5.2"}}
        self.assertTrue(verify("最低温度为负5.2摄氏度。", rules, evidence).passed)
        self.assertTrue(verify("最低温度为−5.2摄氏度。", rules, evidence).passed)
        self.assertFalse(verify("最低温度为负6.2摄氏度。", rules, evidence).passed)

    def test_evidence_verifier_reads_numbers_next_to_chinese_text(self):
        rules = (AcceptanceRule(type="numbers_grounded"),)
        evidence = {"sales": {"output": "1287"}}
        self.assertTrue(verify("北区销售额为1287。", rules, evidence).passed)
        self.assertFalse(verify("北区销售额为1378。", rules, evidence).passed)

    def test_sentence_and_required_content_rules(self):
        rules = (
            AcceptanceRule(type="contains_all", value=["144", "12"]),
            AcceptanceRule(type="max_sentences", value=1),
        )
        accepted = verify("144 除以 12 等于 12。", rules)
        rejected = verify("结果是 12。这个结果来自计算。", rules)
        self.assertTrue(accepted.passed)
        self.assertFalse(rejected.passed)
        self.assertEqual(len(rejected.failures), 2)

    def test_numeric_equals_ignores_decimal_rendering(self):
        integer_rule = (AcceptanceRule(type="equals", value="12"),)
        decimal_rule = (AcceptanceRule(type="equals", value="10.0"),)
        self.assertTrue(verify("12.0", integer_rule).passed)
        self.assertTrue(verify("10", decimal_rule).passed)
        self.assertFalse(verify("12.5", integer_rule).passed)

    def test_math_tool_uses_exact_decimal_arithmetic(self):
        registry = build_default_registry(StubBackend())
        program = TaskProgram.from_dict(
            {
                "goal": "exact decimal",
                "final_step": "calculate",
                "steps": [
                    {
                        "id": "calculate",
                        "capability": "tool.math",
                        "input": {"expression": "7.25 * 3.2"},
                        "acceptance": [{"type": "equals", "value": "23.2"}],
                    }
                ],
            }
        )
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(report.final_output, "23.2")

    def test_records_tool_filters_and_aggregates_exactly(self):
        registry = build_default_registry(StubBackend())
        program = TaskProgram.from_dict(
            {
                "goal": "sum north sales",
                "final_step": "aggregate",
                "steps": [
                    {
                        "id": "aggregate",
                        "capability": "tool.records",
                        "input": {
                            "records": [
                                {"region": "north", "sales": 7.25},
                                {"region": "south", "sales": 100},
                                {"region": "north", "sales": 3.2},
                            ],
                            "where": {"region": "north"},
                            "operation": {"op": "sum", "field": "sales"},
                        },
                        "acceptance": [{"type": "equals", "value": "10.45"}],
                    }
                ],
            }
        )
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(report.final_output, "10.45")

    def test_literal_tool_preserves_evidence_text(self):
        registry = build_default_registry(StubBackend())
        program = TaskProgram.from_dict(
            {
                "goal": "literal evidence",
                "final_step": "source",
                "steps": [
                    {
                        "id": "source",
                        "capability": "tool.literal",
                        "input": {"value": "原始记录 17"},
                        "acceptance": [{"type": "equals", "value": "原始记录 17"}],
                    }
                ],
            }
        )
        report = NeuralCapabilityVM(registry).run(program)
        self.assertEqual(report.final_output, "原始记录 17")

    def test_forbidden_content_and_character_limit_rules(self):
        rules = (
            AcceptanceRule(type="contains_none", value=["网络故障", "退款100元"]),
            AcceptanceRule(type="max_chars", value=12),
        )
        self.assertTrue(verify("根因尚未确定。", rules).passed)
        self.assertFalse(verify("根因是网络故障。", rules).passed)
        self.assertFalse(verify("这是一段明显超过十二个字符的状态说明。", rules).passed)

    def test_ordered_content_allows_words_between_required_terms(self):
        rules = (AcceptanceRule(type="contains_ordered", value=["B", "更快"]),)
        self.assertTrue(verify("方案B延迟更低，因此更快。", rules).passed)
        self.assertFalse(verify("更快的方案是A。", rules).passed)

    def test_same_clause_ordered_does_not_match_across_claims(self):
        rules = (
            AcceptanceRule(type="same_clause_ordered", value=["B", "快"]),
            AcceptanceRule(type="same_clause_ordered", value=["A", "便宜"]),
        )
        correct = "方案B延迟更低，所以更快；方案A成本更低，所以更便宜。"
        reversed_claim = "方案B比方案A更快。因此B更便宜，而A更慢。"
        self.assertTrue(verify(correct, rules).passed)
        self.assertFalse(verify(reversed_claim, rules).passed)

    def test_model_prompt_uses_compact_verified_evidence(self):
        program = TaskProgram.from_dict(
            {
                "goal": "compact prompt",
                "final_step": "write",
                "steps": [
                    {
                        "id": "write",
                        "capability": "model.text",
                        "instruction": "概括",
                        "depends_on": [],
                        "acceptance": [{"type": "non_empty"}],
                    }
                ],
            }
        )
        context = {
            "source": {
                "step_id": "source",
                "capability": "tool.literal",
                "input": {"value": "duplicated"},
                "output": "唯一证据",
                "verification": {"passed": True},
            }
        }
        prompt = OllamaBackend._build_prompt(program.steps[0], context, [])
        self.assertIn("唯一证据", prompt)
        self.assertNotIn("duplicated", prompt)
        self.assertNotIn("tool.literal", prompt)

    def test_model_prompt_omits_relation_guard_trace(self):
        captured = []
        registry = CapabilityRegistry()
        registry.register("source", lambda step, context, feedback: "A延迟80毫秒")
        registry.register("guard", lambda step, context, feedback: {
            "status": "supported", "checks": [{"values": {"A": "80"}}]})

        def model(step, context, feedback):
            captured.append(context)
            return "完成"

        registry.register("model.text", model)
        program = TaskProgram.from_dict(
            {"goal": "write", "final_step": "write", "steps": [
                {"id": "source", "capability": "source"},
                {"id": "guard", "capability": "guard", "depends_on": ["source"]},
                {"id": "write", "capability": "model.text", "depends_on": ["source", "guard"],
                 "control_dependencies": ["guard"], "acceptance": [{"type": "non_empty"}]},
            ]}
        )
        NeuralCapabilityVM(registry).run(program)
        self.assertEqual(set(captured[0]), {"source"})
        self.assertEqual(captured[0]["source"]["output"], "A延迟80毫秒")

    def test_model_prompt_makes_required_relations_explicit(self):
        program = TaskProgram.from_dict(
            {
                "goal": "compare",
                "final_step": "write",
                "steps": [
                    {
                        "id": "write",
                        "capability": "model.text",
                        "acceptance": [
                            {"type": "same_clause_ordered", "value": ["B", "更快"]},
                            {"type": "same_clause_ordered", "value": ["A", "更便宜"]},
                        ],
                    }
                ],
            }
        )
        prompt = OllamaBackend._build_prompt(program.steps[0], {}, [])
        self.assertIn("不可只写其反向关系：B更快；A更便宜", prompt)

    def test_json_fence_is_removed_before_vm_verification(self):
        rules = (AcceptanceRule(type="json"),)
        value = '```json\n{"status":"已支付"}\n```'
        self.assertEqual(normalize_for_rules(value, rules), '{"status":"已支付"}')

    def test_duplicate_numeric_tail_is_removed_for_one_sentence_output(self):
        rules = (AcceptanceRule(type="max_sentences", value=1),)
        value = "成功率从99.8%降至96.1%；根因尚未确定。 96.1% 99.8%"
        self.assertEqual(
            normalize_for_rules(value, rules),
            "成功率从99.8%降至96.1%；根因尚未确定。",
        )

    def test_structured_benchmark_loads_predefined_programs(self):
        cases = load_cases(Path("benchmarks/structured-data.json"))
        self.assertEqual(len(cases), 5)
        self.assertTrue(all(case.program is not None for case in cases))
        self.assertTrue(
            all(case.program.final_step == "explain" for case in cases if case.program)
        )
        self.assertTrue(
            all(case.required_capabilities == ("tool.records",) for case in cases)
        )

    def test_structured_generalization_suite_has_no_reference_programs(self):
        cases = load_cases(Path("benchmarks/structured-generalization.json"))
        self.assertEqual(len(cases), 8)
        self.assertTrue(all(case.program is None for case in cases))
        self.assertTrue(all(case.required_capabilities == ("tool.records",) for case in cases))

    def test_grounded_writing_suite_uses_literal_evidence_and_model(self):
        cases = load_cases(Path("benchmarks/grounded-writing.json"))
        self.assertEqual(len(cases), 5)
        self.assertTrue(all(case.program is not None for case in cases))
        for case in cases:
            capabilities = {step.capability for step in case.program.steps}
            self.assertEqual(capabilities, {"tool.literal", "model.text"})

    def test_adversarial_writing_suite_uses_unseen_evidence_programs(self):
        cases = load_cases(Path("benchmarks/grounded-writing-adversarial.json"))
        self.assertEqual(len(cases), 5)
        self.assertTrue(all(case.program is not None for case in cases))
        self.assertTrue(all(case.id not in {
            "incident-summary", "uncertain-root-cause", "two-option-comparison",
            "strict-json-extraction", "compact-project-update",
        } for case in cases))

    def test_difficulty_router_sends_risky_math_to_vm(self):
        self.assertFalse(DifficultyRouter.decide("计算 25 乘以 4").use_vm)
        self.assertTrue(DifficultyRouter.decide("计算 3847 乘以 296").use_vm)
        self.assertTrue(DifficultyRouter.decide("计算 7.25 乘以 3.2").use_vm)
        self.assertTrue(DifficultyRouter.decide("计算 1000000 减去 1").use_vm)

    def test_ollama_disables_thinking_by_default(self):
        backend = OllamaBackend(model="qwen3.5:9b")
        self.assertFalse(backend.think)

    def test_semantic_compiler_accepts_fenced_json(self):
        backend = CompilerStubBackend(
            [
                """```json
                {
                  "version": "0.1",
                  "goal": "say done",
                  "final_step": "write",
                  "steps": [{
                    "id": "write",
                    "capability": "model.text",
                    "instruction": "say done",
                    "acceptance": [{"type": "contains", "value": "done"}]
                  }]
                }
                ```"""
            ]
        )
        program = SemanticCompiler(backend).compile("say done")
        self.assertEqual(program.final_step, "write")
        self.assertEqual(program.steps[0].capability, "model.text")

    def test_semantic_compiler_repairs_invalid_program(self):
        backend = CompilerStubBackend(
            [
                '{"goal":"bad","final_step":"x","steps":[]}',
                """{
                  "version":"0.1",
                  "goal":"fixed",
                  "final_step":"x",
                  "steps":[{
                    "id":"x",
                    "capability":"model.text",
                    "instruction":"finish",
                    "acceptance":[{"type":"non_empty"}]
                  }]
                }""",
            ]
        )
        program = SemanticCompiler(backend).compile("finish")
        self.assertEqual(program.goal, "fixed")
        self.assertEqual(len(backend.prompts), 2)
        self.assertIn("上一次编译无效", backend.prompts[1])

    def test_semantic_compiler_rejects_unlisted_capability(self):
        unsafe = """{
          "version":"0.1",
          "goal":"unsafe",
          "final_step":"x",
          "steps":[{
            "id":"x",
            "capability":"tool.shell",
            "instruction":"run",
            "acceptance":[{"type":"non_empty"}]
          }]
        }"""
        backend = CompilerStubBackend([unsafe, unsafe, unsafe])
        with self.assertRaises(CompilationFailed):
            SemanticCompiler(backend).compile("run shell")

    def test_semantic_compiler_repairs_missing_capability_input_and_final_step(self):
        invalid = """{
          "version":"0.1",
          "goal":"计算并说明",
          "final_step":"calculate",
          "steps":[
            {
              "id":"calculate",
              "capability":"tool.math",
              "instruction":"计算 25 乘以 4",
              "input":{},
              "acceptance":[{"type":"equals","value":"100"}]
            },
            {
              "id":"explain",
              "capability":"model.text",
              "instruction":"只用一句话说明结果",
              "depends_on":["calculate"],
              "acceptance":[{"type":"non_empty"}]
            }
          ]
        }"""
        valid = """{
          "version":"0.1",
          "goal":"计算并说明",
          "final_step":"explain",
          "steps":[
            {
              "id":"calculate",
              "capability":"tool.math",
              "instruction":"计算 25 乘以 4",
              "input":{"expression":"25 * 4"},
              "acceptance":[{"type":"equals","value":"100"}]
            },
            {
              "id":"explain",
              "capability":"model.text",
              "instruction":"只用一句话说明结果",
              "depends_on":["calculate"],
              "acceptance":[
                {"type":"non_empty"},
                {"type":"max_sentences","value":1}
              ]
            }
          ]
        }"""
        backend = CompilerStubBackend([invalid, valid])
        program = SemanticCompiler(backend).compile("perform the requested multiplication")
        self.assertEqual(program.final_step, "explain")
        self.assertEqual(program.steps[0].input["expression"], "25 * 4")
        self.assertEqual(program.steps[0].acceptance[0].value, "100")
        self.assertEqual(program.steps[1].depends_on, ("calculate",))
        self.assertTrue(
            any(
                rule.type == "max_sentences" and rule.value == 1
                for rule in program.steps[1].acceptance
            )
        )
        self.assertEqual(len(backend.prompts), 2)

    def test_semantic_compiler_rejects_disconnected_steps(self):
        disconnected = """{
          "version":"0.1",
          "goal":"write",
          "final_step":"final",
          "steps":[
            {"id":"unused","capability":"model.text","acceptance":[{"type":"non_empty"}]},
            {"id":"final","capability":"model.text","acceptance":[{"type":"non_empty"}]}
          ]
        }"""
        backend = CompilerStubBackend([disconnected, disconnected, disconnected])
        with self.assertRaises(CompilationFailed):
            SemanticCompiler(backend).compile("write")

    def test_simple_chinese_math_uses_deterministic_compiler(self):
        backend = CompilerStubBackend([])
        program = SemanticCompiler(backend).compile(
            "计算 25 乘以 4，并只用一句中文说 明结果"
        )

        self.assertEqual(program.final_step, "explain")
        self.assertEqual(program.steps[0].input["expression"], "25 * 4")
        self.assertEqual(program.steps[0].acceptance[0].value, "100")
        self.assertEqual(program.steps[1].depends_on, ("calculate",))
        self.assertTrue(
            any(
                rule.type == "max_sentences" and rule.value == 1
                for rule in program.steps[1].acceptance
            )
        )
        self.assertEqual(backend.prompts, [])

    def test_grounded_writing_uses_deterministic_contract_compiler(self):
        compiler = SemanticCompiler(CompilerStubBackend([]))
        program = compiler.compile(
            "根据记录写一句不超过60个字符的摘要。记录：Atlas持续17分钟，"
            "影响320名用户。必须包含Atlas、17分钟和320名用户。"
        )

        self.assertEqual(
            [step.capability for step in program.steps],
            ["tool.literal", "model.text"],
        )
        self.assertEqual(program.steps[0].input["value"], "Atlas持续17分钟，影响320名用户")
        rule_types = [rule.type for rule in program.steps[1].acceptance]
        self.assertIn("contains_all", rule_types)
        self.assertIn("numbers_grounded", rule_types)
        self.assertIn("max_sentences", rule_types)
        self.assertIn("max_chars", rule_types)

    def test_implicit_grounded_writing_language_compiles_without_model(self):
        compiler = SemanticCompiler(CompilerStubBackend([]))
        program = compiler.compile(
            "请把事实写成一句话，最多55字。事实：Helios持续14分钟，影响76人。"
            "成稿需提到Helios、14分钟和76人。"
        )
        final = program.steps[-1]
        contains = next(rule for rule in final.acceptance if rule.type == "contains_all")
        chars = next(rule for rule in final.acceptance if rule.type == "max_chars")
        self.assertEqual(contains.value, ["Helios", "14分钟", "76人"])
        self.assertEqual(chars.value, 55)

    def test_grounded_comparison_compiles_relation_contract(self):
        compiler = SemanticCompiler(CompilerStubBackend([]))
        program = compiler.compile(
            "根据数据比较方案A延迟120毫秒、成本0.04元；方案B延迟85毫秒、"
            "成本0.07元。必须包含全部四个数字，并明确B更快、A更便宜。"
        )
        final = program.steps[-1]
        relations = [
            rule.value for rule in final.acceptance if rule.type == "relation_claim"
        ]
        self.assertEqual(
            relations,
            [
                {"entity": "B", "relation": "faster"},
                {"entity": "A", "relation": "cheaper"},
            ],
        )
        math_steps = [step for step in program.steps if step.capability == "tool.math"]
        self.assertEqual(math_steps, [])
        self.assertEqual(program.steps[-1].capability, "tool.comparison_text")
        self.assertEqual(program.steps[-1].depends_on, ("evidence", "relation_guard"))

    def test_grounded_superlative_relations_remain_strict(self):
        compiler = SemanticCompiler(CompilerStubBackend([]))
        program = compiler.compile(
            "根据数据比较方案：A延迟160；B延迟90；C延迟120。"
            "必须包含全部三个数字，并明确B最快、A最便宜、C居中。"
        )
        relations = [
            rule.value
            for rule in program.steps[-1].acceptance
            if rule.type == "relation_claim"
        ]
        self.assertEqual(
            relations,
            [
                {"entity": "B", "relation": "fastest"},
                {"entity": "A", "relation": "cheapest"},
                {"entity": "C", "relation": "middle_latency"},
            ],
        )

    def test_relation_claim_accepts_controlled_synonyms(self):
        rules = (
            AcceptanceRule(
                type="relation_claim",
                value={"entity": "A", "relation": "cheapest"},
            ),
        )
        self.assertTrue(verify("方案A的成本最低。", rules).passed)
        self.assertFalse(verify("方案B的成本最低。", rules).passed)

        middle = (
            AcceptanceRule(
                type="relation_claim",
                value={"entity": "C", "relation": "middle_latency"},
            ),
        )
        self.assertTrue(verify("C响应时间居中。", middle).passed)

    def test_deterministic_math_handles_decimal_division(self):
        backend = CompilerStubBackend([])
        program = SemanticCompiler(backend).compile("请计算 7.5 除以 2.5")
        self.assertEqual(program.final_step, "calculate")
        self.assertEqual(program.steps[0].input["expression"], "7.5 / 2.5")
        self.assertEqual(program.steps[0].acceptance[0].value, "3")

    def test_benchmark_compares_direct_and_vm_with_same_acceptance(self):
        case = BenchmarkCase(
            id="multiply",
            request="计算 25 乘以 4，并只用一句中文说明结果",
            acceptance=(
                AcceptanceRule(type="contains_all", value=["25", "4", "100"]),
                AcceptanceRule(type="max_sentences", value=1),
            ),
        )
        runner = BenchmarkRunner(lambda model: BenchmarkStubBackend())
        results = runner.run([case], ["stub"])
        rows = summarize(results)

        self.assertEqual(
            [result.mode for result in results], ["direct", "vdnc", "adaptive"]
        )
        self.assertTrue(all(result.passed for result in results))
        self.assertEqual(rows[0]["passed"], 1)
        self.assertEqual(rows[1]["passed"], 1)
        self.assertEqual(rows[2]["passed"], 1)
        self.assertEqual(rows[2]["fallbacks"], 0)
        self.assertEqual(sum(row["model_calls"] for row in rows), 3)
        self.assertEqual(sum(row["zero_model_tasks"] for row in rows), 0)
        self.assertEqual(len(runner.startup_metrics), 1)
        self.assertEqual(runner.startup_metrics[0]["model_calls"], 1)

    def test_adaptive_benchmark_falls_back_after_direct_failure(self):
        class AdaptiveBackend(BenchmarkStubBackend):
            def __init__(self):
                super().__init__()

            def generate_prompt(self, prompt):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
                if "直接完成用户任务" in prompt:
                    return "100"
                return "25 乘以 4 等于 100。"

        case = BenchmarkCase(
            id="multiply",
            request="计算 25 乘以 4，并只用一句中文说明结果",
            acceptance=(
                AcceptanceRule(type="contains_all", value=["25", "4", "100"]),
                AcceptanceRule(type="max_sentences", value=1),
            ),
        )
        backend = AdaptiveBackend()
        runner = BenchmarkRunner(lambda model: backend)
        results = runner.run([case], ["stub"])
        adaptive = next(result for result in results if result.mode == "adaptive")

        self.assertTrue(adaptive.passed)
        self.assertEqual(adaptive.fallbacks, 1)
        self.assertEqual(adaptive.model_calls, 2)

    def test_cascade_normalizes_json_without_second_model_call(self):
        class FencedJsonBackend(BenchmarkStubBackend):
            def generate_prompt(self, prompt):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
                return '```json\n{"value": 42}\n```'

        case = BenchmarkCase(
            id="json",
            request="return json",
            acceptance=(AcceptanceRule(type="json"),),
        )
        results = BenchmarkRunner(lambda model: FencedJsonBackend()).run(
            [case], ["stub"], modes=["cascade"]
        )
        result = results[0]
        self.assertTrue(result.passed)
        self.assertEqual(result.output, '{"value": 42}')
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.fallbacks, 0)
        self.assertEqual(result.normalizations, 1)
        self.assertEqual(summarize(results)[0]["normalizations"], 1)

    def test_cascade_enters_vm_when_direct_output_cannot_be_normalized(self):
        class CascadeBackend(BenchmarkStubBackend):
            def generate_prompt(self, prompt):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
                return "缺少目标" if "直接完成用户任务" in prompt else "包含目标"

        program = TaskProgram.from_dict(
            {
                "goal": "repair",
                "final_step": "write",
                "steps": [
                    {
                        "id": "write",
                        "capability": "model.text",
                        "instruction": "包含目标",
                        "acceptance": [{"type": "contains", "value": "包含目标"}],
                    }
                ],
            }
        )
        case = BenchmarkCase(
            id="repair",
            request="包含目标",
            acceptance=(AcceptanceRule(type="contains", value="包含目标"),),
            program=program,
        )
        results = BenchmarkRunner(lambda model: CascadeBackend()).run(
            [case], ["stub"], modes=["cascade"]
        )
        self.assertTrue(results[0].passed)
        self.assertEqual(results[0].model_calls, 2)
        self.assertEqual(results[0].fallbacks, 1)
        self.assertEqual(results[0].normalizations, 0)
        self.assertEqual(results[0].attempt_trace["write"][0]["output"], "包含目标")

    def test_contract_risk_router_detects_multiple_entity_relations(self):
        decision = ContractRiskRouter.decide(
            (
                AcceptanceRule(type="same_clause_ordered", value=["B", "最快"]),
                AcceptanceRule(type="same_clause_ordered", value=["A", "最便宜"]),
                AcceptanceRule(type="max_sentences", value=2),
            )
        )
        self.assertTrue(decision.use_vm)

    def test_request_risk_router_uses_original_relation_language(self):
        risky = RequestRiskRouter.decide(
            "比较方案A和方案B，明确B最快、A最便宜。"
        )
        ordinary = RequestRiskRouter.decide(
            "根据记录写一句状态说明，必须包含版本和日期。"
        )
        self.assertTrue(risky.use_vm)
        self.assertFalse(ordinary.use_vm)

    def test_routing_benchmark_uses_no_model_calls(self):
        case = BenchmarkCase(
            id="route-relations",
            request="方案A延迟较低，方案B成本更低；明确A更快、B更便宜。",
            acceptance=(),
            expected_vm_route=True,
        )
        runner = BenchmarkRunner(lambda model: BenchmarkStubBackend())
        results = runner.run([case], ["router"], modes=["routing"])

        self.assertTrue(results[0].passed)
        self.assertEqual(results[0].model_calls, 0)
        self.assertEqual(results[0].fallbacks, 1)
        self.assertTrue(runner.startup_metrics[0]["skipped"])

    def test_selective_mode_skips_failed_direct_attempt_for_relation_risk(self):
        class RelationBackend(BenchmarkStubBackend):
            def generate_prompt(self, prompt):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
                if "直接完成用户任务" in prompt:
                    return "A最快，B最便宜"
                return "B最快，A最便宜"

        acceptance = (
            AcceptanceRule(type="same_clause_ordered", value=["B", "最快"]),
            AcceptanceRule(type="same_clause_ordered", value=["A", "最便宜"]),
        )
        program = TaskProgram.from_dict(
            {
                "goal": "compare relations",
                "final_step": "write",
                "steps": [
                    {
                        "id": "write",
                        "capability": "model.text",
                        "acceptance": [
                            {"type": "same_clause_ordered", "value": ["B", "最快"]},
                            {"type": "same_clause_ordered", "value": ["A", "最便宜"]},
                        ],
                    }
                ],
            }
        )
        case = BenchmarkCase(
            id="relations",
            request="比较方案A与方案B，明确B最快、A最便宜",
            acceptance=acceptance,
            program=program,
        )
        results = BenchmarkRunner(lambda model: RelationBackend()).run(
            [case], ["stub"], modes=["selective"]
        )

        self.assertTrue(results[0].passed)
        self.assertEqual(results[0].model_calls, 1)
        self.assertEqual(results[0].fallbacks, 1)

    def test_structured_e2e_recompiles_request_and_counts_compiler_call(self):
        class StructuredE2EBackend(BenchmarkStubBackend):
            def generate_prompt(self, prompt):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 30, 20))
                if "VDNC VM 的语义编译器" in prompt:
                    return """{
                      "version":"0.1",
                      "goal":"统计逾期订单数量",
                      "final_step":"explain",
                      "steps":[
                        {
                          "id":"aggregate",
                          "capability":"tool.records",
                          "input":{
                            "records":[
                              {"status":"逾期"},
                              {"status":"已支付"},
                              {"status":"逾期"}
                            ],
                            "where":{"status":"逾期"},
                            "operation":{"op":"count"}
                          },
                          "acceptance":[{"type":"equals","value":"2"}]
                        },
                        {
                          "id":"explain",
                          "capability":"tool.template",
                          "input":{"template":"逾期订单数量为{aggregate}个。"},
                          "depends_on":["aggregate"],
                          "acceptance":[
                            {"type":"contains_all","value":["逾期","2"]},
                            {"type":"numbers_grounded"},
                            {"type":"max_sentences","value":1}
                          ]
                        }
                      ]
                    }"""
                if "直接完成用户任务" in prompt:
                    return "共有 3 个。"
                return "准备完成"

            def generate_structured(self, prompt, schema):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 20, 10))
                self.last_schema = schema
                return """{
                  "records":[
                    {"status":"逾期"},
                    {"status":"已支付"},
                    {"status":"逾期"}
                  ],
                  "where":{"status":"逾期"},
                  "operation":{"op":"count","field":""},
                  "answer_prefix":"逾期订单数量为",
                  "answer_suffix":"个。"
                }"""

        reference_program = TaskProgram.from_dict(
            {
                "goal": "reference program must not be used by e2e",
                "final_step": "aggregate",
                "steps": [
                    {
                        "id": "aggregate",
                        "capability": "tool.records",
                        "input": {
                            "records": [{"status": "逾期"}, {"status": "逾期"}],
                            "where": {"status": "逾期"},
                            "operation": {"op": "count"},
                        },
                        "acceptance": [{"type": "equals", "value": "2"}],
                    }
                ],
            }
        )
        case = BenchmarkCase(
            id="late-count",
            request="订单状态为逾期、已支付、逾期，统计逾期订单数量。",
            acceptance=(AcceptanceRule(type="contains_all", value=["逾期", "2"]),),
            program=reference_program,
            required_capabilities=("tool.records",),
        )
        results = BenchmarkRunner(lambda model: StructuredE2EBackend()).run(
            [case], ["stub"]
        )
        e2e = next(result for result in results if result.mode == "e2e")

        self.assertTrue(e2e.passed)
        self.assertEqual(e2e.output, "逾期订单数量为2个。")
        self.assertEqual(e2e.model_calls, 1)
        self.assertEqual(e2e.prompt_tokens, 20)
        self.assertEqual(e2e.output_tokens, 10)
        self.assertEqual(e2e.fallbacks, 1)
        self.assertIsNotNone(e2e.compiled_program)
        self.assertEqual(e2e.compiled_program["final_step"], "explain")

    def test_record_query_compiler_lowers_small_structured_plan_to_valid_dag(self):
        class StructuredBackend:
            def __init__(self):
                self.schema = None

            def generate_structured(self, prompt, schema):
                self.schema = schema
                self.prompt = prompt
                return """{
                  "records":[
                    {"class":"A班","score":83.5},
                    {"class":"B班","score":72},
                    {"class":"A班","score":94.5}
                  ],
                  "where":{"class":"A班"},
                  "operation":{"op":"average","field":"score"},
                  "answer_prefix":"A班平均分为",
                  "answer_suffix":"分。"
                }"""

            def generate_prompt(self, prompt):
                raise AssertionError("record queries should use structured generation")

        backend = StructuredBackend()
        compiler = SemanticCompiler(backend)
        program = compiler._compile_record_query(
            "成绩记录为：A班83.5、B班72、A班94.5。计算A班平均分，只用一句中文回答。"
        )

        self.assertIs(backend.schema, SemanticCompiler.RECORD_QUERY_SCHEMA)
        self.assertEqual(program.final_step, "explain")
        self.assertEqual(program.steps[0].capability, "tool.records")
        self.assertEqual(program.steps[0].input["operation"]["op"], "average")
        self.assertEqual(program.steps[1].capability, "tool.template")
        self.assertTrue(
            any(rule.type == "max_sentences" for rule in program.steps[1].acceptance)
        )
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "A班平均分为89分。")

    def test_record_query_compiler_rejects_changed_source_number(self):
        invalid_plan = """{
          "records":[{"region":"北区","sales":1378}],
          "where":{"region":"北区"},
          "operation":{"op":"sum","field":"sales"},
          "answer_prefix":"北区总和为",
          "answer_suffix":"。"
        }"""
        backend = CompilerStubBackend([invalid_plan])
        with self.assertRaisesRegex(CompilationFailed, "数字与用户原文不一致"):
            SemanticCompiler(backend, max_attempts=1)._compile_record_query(
                "销售记录为：北区1287。计算北区销售额总和。"
            )

    def test_numeric_record_list_uses_deterministic_frontend(self):
        backend = CompilerStubBackend([])
        program = SemanticCompiler(backend).compile(
            "响应时间记录为：网页120、移动端85、网页100、移动端95、网页80。"
            "计算网页的平均响应时间，只用一句中文回答。"
        )
        self.assertEqual(backend.prompts, [])
        self.assertEqual(program.steps[0].input["where"], {"category": "网页"})
        self.assertEqual(
            program.steps[0].input["operation"],
            {"op": "average", "field": "value"},
        )
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "网页平均值为100。")

    def test_unfiltered_negative_list_uses_deterministic_frontend(self):
        backend = CompilerStubBackend([])
        program = SemanticCompiler(backend).compile(
            "六个温度读数分别为负2.5、3.1、负7.25、0、4.8、负1。"
            "找出最低温度，只用一句中文回答。"
        )
        self.assertEqual(backend.prompts, [])
        self.assertEqual(program.steps[0].input["where"], {})
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "最低值为-7.25。")

    def test_filtered_shortest_list_uses_deterministic_frontend(self):
        backend = CompilerStubBackend([])
        program = SemanticCompiler(backend).compile(
            "班级用时记录为：一班18.2、二班17.9、一班16.5、二班19.1、一班17.3。"
            "找出一班最短用时，只用一句中文回答。"
        )
        self.assertEqual(backend.prompts, [])
        self.assertEqual(program.steps[0].input["where"], {"category": "一班"})
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "一班最短值为16.5。")

    def test_categorical_count_uses_deterministic_frontend(self):
        backend = CompilerStubBackend([])
        program = SemanticCompiler(backend).compile(
            "质检结果依次为：合格、返工、合格、报废、返工、合格、返工、合格。"
            "统计返工项目数量，只用一句中文回答。"
        )
        self.assertEqual(backend.prompts, [])
        self.assertEqual(program.steps[0].input["where"], {"category": "返工"})
        self.assertEqual(program.steps[0].input["operation"], {"op": "count"})
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "返工数量为3。")

    def test_record_plan_repairs_numeric_field_from_record_types(self):
        plan = {
            "records": [
                {"region": "北区", "sales": 137},
                {"region": "南区", "sales": 512},
            ],
            "where": {"region": "北区"},
            "operation": {"op": "sum", "field": "北区"},
            "answer_prefix": "北区销售额总和为",
            "answer_suffix": "。",
        }
        fixed = SemanticCompiler._normalize_record_plan(
            plan, "销售记录为：北区137、南区512。计算北区销售额总和。"
        )
        self.assertEqual(fixed["operation"]["field"], "sales")

    def test_record_plan_converts_dynamic_category_columns_to_rows(self):
        plan = {
            "records": [
                {"北区": 137},
                {"南区": 512},
                {"北区": 246},
            ],
            "where": {},
            "operation": {"op": "sum", "field": "北区"},
            "answer_prefix": "北区销售额总和为",
            "answer_suffix": "。",
        }
        request = "销售记录为：北区137、南区512、北区246。计算北区销售额总和。"
        fixed = SemanticCompiler._normalize_record_plan(plan, request)
        SemanticCompiler._validate_record_grounding(fixed["records"], request)
        self.assertEqual(fixed["where"], {"category": "北区"})
        self.assertEqual(fixed["operation"]["field"], "value")
        program = SemanticCompiler._lower_record_query(fixed, request)
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "北区销售额总和为383。")

    def test_record_plan_converts_labeled_dynamic_numeric_fields(self):
        plan = {
            "records": [
                {"地区": "北区", "北区": 137},
                {"地区": "南区", "南区": 512},
                {"地区": "北区", "北区": 246},
            ],
            "where": {},
            "operation": {"op": "sum", "field": "北区"},
            "answer_prefix": "北区销售额总和为",
            "answer_suffix": "。",
        }
        request = "销售记录为：北区137、南区512、北区246。计算北区销售额总和。"
        fixed = SemanticCompiler._normalize_record_plan(plan, request)
        self.assertEqual(fixed["where"], {"category": "北区"})
        self.assertEqual(fixed["operation"]["field"], "value")
        self.assertEqual(fixed["records"][0], {"category": "北区", "value": 137})

    def test_record_plan_decodes_compact_category_value_strings(self):
        plan = {
            "records": [
                {"record": "北区137"},
                {"record": "南区512"},
                {"record": "北区246"},
                {"record": "东区88"},
            ],
            "where": {},
            "operation": {"op": "sum", "field": "北区"},
            "answer_prefix": "北区销售额总和：",
            "answer_suffix": "。",
        }
        request = "销售记录为：北区137、南区512、北区246、东区88。计算北区销售额总和。"
        fixed = SemanticCompiler._normalize_record_plan(plan, request)
        SemanticCompiler._validate_record_grounding(fixed["records"], request)
        self.assertEqual(fixed["where"], {"category": "北区"})
        self.assertEqual(fixed["operation"], {"op": "sum", "field": "value"})
        program = SemanticCompiler._lower_record_query(fixed, request)
        report = NeuralCapabilityVM(build_default_registry(StubBackend())).run(program)
        self.assertEqual(report.final_output, "北区销售额总和：383。")

    def test_record_plan_decodes_compact_negative_decimal(self):
        plan = {
            "records": [{"record": "一月负5.2"}, {"record": "二月3.1"}],
            "where": {},
            "operation": {"op": "average", "field": "temperature"},
            "answer_prefix": "平均温度为",
            "answer_suffix": "度。",
        }
        request = "温度记录为：一月负5.2、二月3.1。计算平均温度。"
        fixed = SemanticCompiler._normalize_record_plan(plan, request)
        SemanticCompiler._validate_record_grounding(fixed["records"], request)
        self.assertEqual(fixed["records"][0], {"category": "一月", "value": "-5.2"})

    def test_record_plan_recovers_count_filter_from_answer_subject(self):
        plan = {
            "records": [
                {"status": "逾期"},
                {"status": "已支付"},
                {"status": "逾期"},
            ],
            "where": {},
            "operation": {"op": "count", "field": ""},
            "answer_prefix": "逾期订单数量",
            "answer_suffix": "。",
        }
        fixed = SemanticCompiler._normalize_record_plan(
            plan, "订单状态依次为：逾期、已支付、逾期。统计逾期订单数量。"
        )
        self.assertEqual(fixed["where"], {"status": "逾期"})

    def test_record_plan_recovers_unfiltered_values_from_source(self):
        plan = {
            "records": [
                {"warehouse": 1},
                {"warehouse": 2},
                {"warehouse": 3},
                {"warehouse": 4},
            ],
            "where": {},
            "operation": {"op": "max", "field": "warehouse"},
            "answer_prefix": "最大库存数量为",
            "answer_suffix": "。",
        }
        request = "四个仓库的库存数量分别为120、75、210、160。找出最大库存数量。"
        fixed = SemanticCompiler._normalize_record_plan(plan, request)
        SemanticCompiler._validate_record_grounding(fixed["records"], request)
        self.assertEqual(fixed["records"], [
            {"value": "120"}, {"value": "75"},
            {"value": "210"}, {"value": "160"},
        ])
        self.assertEqual(fixed["operation"]["field"], "value")

    def test_benchmark_can_run_only_e2e_and_reports_progress(self):
        class StructuredE2EBackend(BenchmarkStubBackend):
            def generate_prompt(self, prompt):
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
                if "VDNC VM 的语义编译器" in prompt:
                    return """{
                      "version":"0.1",
                      "goal":"count records",
                      "final_step":"aggregate",
                      "steps":[{
                        "id":"aggregate",
                        "capability":"tool.records",
                        "input":{
                          "records":[{"kind":"A"},{"kind":"A"}],
                          "where":{"kind":"A"},
                          "operation":{"op":"count"}
                        },
                        "acceptance":[{"type":"equals","value":"2"}]
                      }]
                    }"""
                return "准备完成"

        reference = TaskProgram.from_dict(
            {
                "goal": "reference",
                "final_step": "aggregate",
                "steps": [
                    {
                        "id": "aggregate",
                        "capability": "tool.records",
                        "input": {
                            "records": [{"kind": "A"}, {"kind": "A"}],
                            "where": {"kind": "A"},
                            "operation": {"op": "count"},
                        },
                    }
                ],
            }
        )
        case = BenchmarkCase(
            id="count",
            request="count two A records",
            acceptance=(AcceptanceRule(type="equals", value="2"),),
            program=reference,
            required_capabilities=("tool.records",),
        )
        progress = []
        results = BenchmarkRunner(lambda model: StructuredE2EBackend()).run(
            [case], ["stub"], modes=["e2e"], on_progress=progress.append
        )

        self.assertEqual([result.mode for result in results], ["e2e"])
        self.assertTrue(results[0].passed)
        self.assertEqual(summarize(results)[0]["zero_model_tasks"], 0)
        self.assertTrue(any("[1/1]" in message for message in progress))
        self.assertTrue(any("通过" in message for message in progress))

    def test_benchmark_counts_deterministic_e2e_as_zero_model_task(self):
        case = BenchmarkCase(
            id="deterministic-sum",
            request="数值分别为1、1。计算总和。",
            acceptance=(AcceptanceRule(type="contains", value="2"),),
            required_capabilities=("tool.records",),
        )
        results = BenchmarkRunner(lambda model: BenchmarkStubBackend()).run(
            [case], ["stub"], modes=["e2e"]
        )
        self.assertTrue(results[0].passed)
        self.assertEqual(results[0].model_calls, 0)
        self.assertEqual(summarize(results)[0]["zero_model_tasks"], 1)

    def test_benchmark_can_skip_model_warmup(self):
        backend = BenchmarkStubBackend()
        case = BenchmarkCase(
            id="deterministic-sum",
            request="数值分别为1、1。计算总和。",
            acceptance=(AcceptanceRule(type="contains", value="2"),),
            required_capabilities=("tool.records",),
        )
        runner = BenchmarkRunner(lambda model: backend)
        results = runner.run([case], ["stub"], modes=["e2e"], warmup=False)
        self.assertTrue(results[0].passed)
        self.assertEqual(backend.metrics, [])
        self.assertTrue(runner.startup_metrics[0]["skipped"])

    def test_benchmark_uses_independent_requested_seeds(self):
        class SeedBackend(BenchmarkStubBackend):
            def __init__(self):
                super().__init__()
                self.seed = 42
                self.temperature = 0.2
                self.seen_seeds = []

            def generate_prompt(self, prompt):
                del prompt
                self.seen_seeds.append(self.seed)
                self.metrics.append(ModelCallMetrics(0.01, 0.01, 0.0, 10, 6))
                return "ok"

        backend = SeedBackend()
        case = BenchmarkCase(
            id="seeded",
            request="return ok",
            acceptance=(AcceptanceRule(type="contains", value="ok"),),
        )
        results = BenchmarkRunner(lambda model: backend).run(
            [case],
            ["stub"],
            repetitions=9,
            modes=["direct"],
            warmup=False,
            seeds=[11, 23, 37],
        )

        self.assertEqual([result.seed for result in results], [11, 23, 37])
        self.assertEqual([result.temperature for result in results], [0.2] * 3)
        self.assertEqual(backend.seen_seeds, [11, 23, 37])


if __name__ == "__main__":
    unittest.main()
