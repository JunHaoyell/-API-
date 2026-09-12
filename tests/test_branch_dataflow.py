from __future__ import annotations

import copy
import json
import unittest

from experiments.branch_dataflow_fixture import branching_program, execution_fixture
from experiments.capability_dataflow_fixture import composed_program
from vdnc_vm.capability_dataflow import (
    CapabilityDataflowError,
    CapabilityDataflowExecutionError,
    CapabilityDataflowProgram,
    CapabilityDataflowStaticVerifier,
    CapabilityDataflowVM,
)


class BranchDataflowTests(unittest.TestCase):
    def static_result(self, data):
        return CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data))

    def test_v03_branch_join_executes(self):
        program, leases, host = execution_fixture()
        result = CapabilityDataflowVM(host).run(program, leases)
        self.assertEqual(result.output, {"result": 7})
        self.assertEqual(result.executed_invocations, 3)
        self.assertEqual(host.calls, ["left", "right", "consumer"])

    def test_v02_program_remains_accepted_and_digest_stable(self):
        program = composed_program()
        self.assertTrue(CapabilityDataflowStaticVerifier().verify(program).passed)
        self.assertEqual(program.digest, "c244cfb5afe3dcd8341e509654a41261b4bf2c4af500ae975a273484f185c40c")

    def test_join_requires_v03(self):
        data = branching_program().as_dict(); data["version"] = "vdnc-cap-isa/0.2"
        result = self.static_result(data)
        self.assertFalse(result.passed)
        self.assertTrue(any("opcode_requires_v0.3" in x for x in result.reasons))

    def test_join_rejects_raw_branch(self):
        data = branching_program().as_dict(); data["instructions"][7]["args"]["inputs"]["right"] = {"$ref": "%raw_right"}
        result = self.static_result(data)
        self.assertTrue(any("unverified_dataflow_forbidden" in x for x in result.reasons))

    def test_join_rejects_forward_or_unknown_branch(self):
        data = branching_program().as_dict(); data["instructions"][7]["args"]["inputs"]["right"] = {"$ref": "%future"}
        result = self.static_result(data)
        self.assertTrue(any("unknown_or_forward_dataflow_ref" in x for x in result.reasons))

    def test_join_rejects_duplicate_source_register(self):
        data = branching_program().as_dict(); data["instructions"][7]["args"]["inputs"]["right"] = {"$ref": "%verified_left", "path": "value"}
        result = self.static_result(data)
        self.assertTrue(any("duplicate_join_source_register" in x for x in result.reasons))

    def test_join_rejects_empty_inputs(self):
        data = branching_program().as_dict(); data["instructions"][7]["args"]["inputs"] = {}
        self.assertTrue(any("join_inputs_required" in x for x in self.static_result(data).reasons))

    def test_join_rejects_nested_or_constant_input(self):
        for value in ({"nested": {"$ref": "%verified_right"}}, 4):
            with self.subTest(value=value):
                data = branching_program().as_dict(); data["instructions"][7]["args"]["inputs"]["right"] = value
                self.assertTrue(any("join_requires_direct_ref" in x for x in self.static_result(data).reasons))

    def test_failed_branch_stops_before_join_consumer(self):
        program, leases, host = execution_fixture(right_output={"wrong": 4})
        with self.assertRaises(CapabilityDataflowExecutionError) as caught:
            CapabilityDataflowVM(host).run(program, leases)
        failure = caught.exception
        self.assertIn("runtime_verification_failed", str(failure))
        self.assertEqual(host.calls, ["left", "right"])
        self.assertEqual(failure.failed_instruction, 6)
        self.assertEqual(failure.executed_invocations, 2)
        self.assertEqual(set(failure.verified_register_digests), {"%verified_left"})
        self.assertEqual(failure.failed_raw_register, "%raw_right")

    def test_failure_evidence_is_provider_blind_and_value_free(self):
        secret = "UNVERIFIED-BRANCH-SECRET"
        program, leases, host = execution_fixture(right_output={"wrong": secret})
        with self.assertRaises(CapabilityDataflowExecutionError) as caught:
            CapabilityDataflowVM(host).run(program, leases)
        public = caught.exception.as_dict()
        encoded = json.dumps(public, sort_keys=True)
        self.assertNotIn(secret, encoded)
        self.assertFalse({"provider", "provider_id", "model", "backend", "opaque_handle"} & set(public))
        self.assertEqual(len(public["partial_execution_graph_digest"]), 64)

    def test_partial_evidence_is_deterministic(self):
        failures = []
        for _ in range(2):
            program, leases, host = execution_fixture(right_output={"wrong": 4})
            with self.assertRaises(CapabilityDataflowExecutionError) as caught:
                CapabilityDataflowVM(host).run(program, leases)
            failures.append(caught.exception.as_dict())
        self.assertEqual(failures[0], failures[1])

    def test_consumer_semantic_drift_is_rejected(self):
        program, leases, host = execution_fixture(consumer_delta=1)
        with self.assertRaisesRegex(CapabilityDataflowExecutionError, "field_sum_refs:mismatch"):
            CapabilityDataflowVM(host).run(program, leases)
        self.assertEqual(host.calls, ["left", "right", "consumer"])

    def test_static_rejection_executes_no_capability(self):
        data = branching_program().as_dict(); data["instructions"][7]["args"]["inputs"]["right"] = {"$ref": "%raw_right"}
        program = CapabilityDataflowProgram.from_dict(data)
        _, leases, host = execution_fixture()
        with self.assertRaises(CapabilityDataflowError):
            CapabilityDataflowVM(host).run(program, leases)
        self.assertEqual(host.calls, [])

    def test_join_digest_changes_with_verified_branch_value(self):
        outputs = []
        for right in (4, 5):
            program, leases, host = execution_fixture(right_output={"value": right})
            outputs.append(CapabilityDataflowVM(host).run(program, leases))
        self.assertNotEqual(outputs[0].execution_graph_digest, outputs[1].execution_graph_digest)
        self.assertEqual(outputs[1].output, {"result": 8})


if __name__ == "__main__":
    unittest.main()
