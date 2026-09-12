import unittest

from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import ProgramError, TaskProgram


class DependencyRoleTests(unittest.TestCase):
    def test_legacy_dependencies_remain_data_dependencies(self):
        program = TaskProgram.from_dict({"goal": "legacy", "final_step": "b", "steps": [
            {"id": "a", "capability": "x"},
            {"id": "b", "capability": "x", "depends_on": ["a"]},
        ]})
        self.assertEqual(program.steps[1].data_dependencies, ("a",))
        self.assertEqual(program.steps[1].control_dependencies, ())

    def test_control_dependencies_must_be_declared_and_unique(self):
        invalid = [
            {"depends_on": [], "control_dependencies": ["a"]},
            {"depends_on": ["a", "a"]},
            {"depends_on": ["a"], "control_dependencies": ["a", "a"]},
            {"depends_on": ["a"], "control_dependencies": "a"},
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ProgramError):
                TaskProgram.from_dict({"goal": "bad", "final_step": "b", "steps": [
                    {"id": "a", "capability": "x"},
                    {"id": "b", "capability": "x", **fields},
                ]})

    def test_capability_name_does_not_decide_visibility(self):
        contexts = []
        registry = CapabilityRegistry()
        registry.register("tool.relations", lambda step, context, feedback: "relation data")
        registry.register("tool.policy", lambda step, context, feedback: "private proof")

        def sink(step, context, feedback):
            contexts.append(context)
            return "ok"

        registry.register("sink", sink)
        program = TaskProgram.from_dict({"goal": "roles", "final_step": "sink", "steps": [
            {"id": "data", "capability": "tool.relations"},
            {"id": "guard", "capability": "tool.policy"},
            {"id": "sink", "capability": "sink", "depends_on": ["data", "guard"],
             "control_dependencies": ["guard"], "acceptance": [{"type": "non_empty"}]},
        ]})
        NeuralCapabilityVM(registry).run(program)
        self.assertEqual(set(contexts[0]), {"data"})
        self.assertEqual(contexts[0]["data"]["output"], "relation data")

    def test_failed_control_dependency_stops_consumer(self):
        calls = []
        registry = CapabilityRegistry()
        registry.register("guard", lambda step, context, feedback: "bad")
        registry.register("sink", lambda step, context, feedback: calls.append("sink") or "ok")
        program = TaskProgram.from_dict({"goal": "stop", "final_step": "sink", "steps": [
            {"id": "guard", "capability": "guard", "max_attempts": 1,
             "acceptance": [{"type": "equals", "value": "good"}]},
            {"id": "sink", "capability": "sink", "depends_on": ["guard"],
             "control_dependencies": ["guard"]},
        ]})
        with self.assertRaises(ExecutionFailed):
            NeuralCapabilityVM(registry).run(program)
        self.assertEqual(calls, [])

    def test_control_output_is_not_available_to_verifier(self):
        registry = CapabilityRegistry()
        registry.register("guard", lambda step, context, feedback: "secret 999")
        registry.register("sink", lambda step, context, feedback: "999")
        program = TaskProgram.from_dict({"goal": "no verifier leak", "final_step": "sink", "steps": [
            {"id": "guard", "capability": "guard"},
            {"id": "sink", "capability": "sink", "depends_on": ["guard"],
             "control_dependencies": ["guard"], "max_attempts": 1,
             "acceptance": [{"type": "numbers_grounded"}]},
        ]})
        with self.assertRaises(ExecutionFailed):
            NeuralCapabilityVM(registry).run(program)
