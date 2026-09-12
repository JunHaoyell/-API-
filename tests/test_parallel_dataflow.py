from __future__ import annotations

import copy
import unittest

from experiments.branch_dataflow_fixture import branching_program
from experiments.parallel_dataflow_fixture import execution_fixture, parallel_program
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM


class ParallelDataflowTests(unittest.TestCase):
    def static(self, data):
        return CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data))

    def test_parallel_program_executes_and_joins(self):
        program, leases, host = execution_fixture(delays={"left": 0.03, "right": 0.03})
        result = CapabilityDataflowVM(host).run(program, leases)
        self.assertEqual(result.output, {"result": 7})
        self.assertEqual(result.executed_invocations, 3)
        self.assertEqual(host.max_active, 2)

    def test_completion_order_does_not_change_public_digests(self):
        results = []
        completion_orders = []
        for delays in ({"left": 0.04, "right": 0.0}, {"left": 0.0, "right": 0.04}):
            program, leases, host = execution_fixture(delays=delays)
            results.append(CapabilityDataflowVM(host).run(program, leases))
            completion_orders.append(host.completed[:2])
        self.assertNotEqual(completion_orders[0], completion_orders[1])
        self.assertEqual(results[0].as_dict(), results[1].as_dict())

    def test_verification_failure_atomically_commits_no_branch(self):
        program, leases, host = execution_fixture(right_output={"wrong": 4})
        with self.assertRaises(CapabilityDataflowExecutionError) as caught:
            CapabilityDataflowVM(host).run(program, leases)
        failure = caught.exception
        self.assertEqual(failure.failed_instruction, 3)
        self.assertEqual(failure.executed_invocations, 2)
        self.assertEqual(failure.verified_register_digests, {})
        self.assertNotIn("consumer", host.started)

    def test_invoke_failure_waits_for_group_and_commits_nothing(self):
        program, leases, host = execution_fixture(raise_stage="right", delays={"left": 0.02})
        with self.assertRaisesRegex(CapabilityDataflowExecutionError, "runtime_parallel_failed:right") as caught:
            CapabilityDataflowVM(host).run(program, leases)
        self.assertCountEqual(host.completed, ["left", "right"])
        self.assertEqual(caught.exception.verified_register_digests, {})
        self.assertNotIn("consumer", host.started)

    def test_failure_digest_is_completion_order_invariant(self):
        evidence = []
        for delays in ({"left": 0.03, "right": 0.0}, {"left": 0.0, "right": 0.03}):
            program, leases, host = execution_fixture(right_output={"wrong": 4}, delays=delays)
            with self.assertRaises(CapabilityDataflowExecutionError) as caught:
                CapabilityDataflowVM(host).run(program, leases)
            evidence.append(caught.exception.as_dict())
        self.assertEqual(evidence[0], evidence[1])

    def test_v03_program_remains_supported(self):
        self.assertTrue(CapabilityDataflowStaticVerifier().verify(branching_program()).passed)

    def test_parallel_requires_v04(self):
        data = parallel_program().as_dict(); data["version"] = "vdnc-cap-isa/0.3"
        self.assertTrue(any("opcode_requires_v0.4" in reason for reason in self.static(data).reasons))

    def test_parallel_requires_two_to_eight_branches(self):
        for branches in ([], parallel_program().as_dict()["instructions"][3]["args"]["branches"][:1]):
            data = parallel_program().as_dict(); data["instructions"][3]["args"]["branches"] = branches
            self.assertTrue(any("parallel_branch_count_invalid" in reason for reason in self.static(data).reasons))

    def test_duplicate_branch_name_rejected(self):
        data = parallel_program().as_dict(); data["instructions"][3]["args"]["branches"][1]["name"] = "left"
        self.assertTrue(any("duplicate_parallel_branch_name" in reason for reason in self.static(data).reasons))

    def test_duplicate_destinations_rejected(self):
        data = parallel_program().as_dict(); data["instructions"][3]["args"]["branches"][1]["verified_dst"] = "%verified_left"
        self.assertTrue(any("duplicate_parallel_destination" in reason for reason in self.static(data).reasons))

    def test_branch_cannot_reference_sibling_raw_value(self):
        data = parallel_program().as_dict(); data["instructions"][3]["args"]["branches"][1]["request"]["payload"]["input"] = {"$ref": "%raw_left"}
        result = self.static(data)
        self.assertTrue(any("unknown_or_forward_dataflow_ref" in reason for reason in result.reasons))

    def test_branch_cannot_use_lease_as_input(self):
        data = parallel_program().as_dict(); data["instructions"][3]["args"]["branches"][0]["request"]["payload"]["input"] = {"$ref": "%left_lease"}
        self.assertTrue(any("unverified_dataflow_forbidden" in reason for reason in self.static(data).reasons))

    def test_static_failure_invokes_nothing(self):
        data = parallel_program().as_dict(); data["instructions"][3]["args"]["branches"][1]["name"] = "left"
        invalid = CapabilityDataflowProgram.from_dict(data)
        _, leases, host = execution_fixture()
        with self.assertRaises(Exception):
            CapabilityDataflowVM(host).run(invalid, leases)
        self.assertEqual(host.invocations, 0)


if __name__ == "__main__":
    unittest.main()
