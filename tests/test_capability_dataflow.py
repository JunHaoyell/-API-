import copy
import unittest

from experiments.capability_dataflow_fixture import composed_program, host_for, lease_for
from vdnc_vm.capability_dataflow import (
    CapabilityDataflowError,
    CapabilityDataflowProgram,
    CapabilityDataflowStaticVerifier,
    CapabilityDataflowVM,
)


class CapabilityDataflowTests(unittest.TestCase):
    def test_verified_stage_output_can_flow_downstream(self):
        p = composed_program()
        a, b = lease_for("producer", "a"), lease_for("consumer", "b")
        result = CapabilityDataflowVM(host_for(a, b, producer_provider="apple", consumer_provider="chrome")).run(
            p, {"producer": a, "consumer": b}
        )
        self.assertEqual(result.output, {"result": 7})
        self.assertEqual(result.executed_invocations, 2)

    def test_raw_output_cannot_flow_to_next_invoke(self):
        d = composed_program().as_dict()
        d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%raw_extract"}
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)
        self.assertTrue(any("unverified_dataflow_forbidden" in x for x in r.reasons))

    def test_nested_raw_reference_is_detected(self):
        d = composed_program().as_dict()
        d["instructions"][4]["args"]["request"]["payload"]["input"] = [{"nested": {"$ref": "%raw_extract"}}]
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)
        self.assertTrue(any("unverified_dataflow_forbidden" in x for x in r.reasons))

    def test_forward_reference_is_rejected(self):
        d = composed_program().as_dict()
        d["instructions"][2]["args"]["request"]["payload"]["input"] = {"$ref": "%verified_transform"}
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)
        self.assertTrue(any("unknown_or_forward_dataflow_ref" in x for x in r.reasons))

    def test_relational_verification_rejects_changed_value(self):
        p = composed_program()
        a, b = lease_for("producer", "a"), lease_for("consumer", "b")
        host = host_for(a, b, producer_provider="chrome", consumer_provider="aion", consumer_delta=1)
        with self.assertRaisesRegex(CapabilityDataflowError, "field_equals_ref:mismatch"):
            CapabilityDataflowVM(host).run(p, {"producer": a, "consumer": b})

    def test_same_program_digest_across_provider_replacement(self):
        p = composed_program()
        pairs = [("apple", "chrome"), ("chrome", "aion"), ("foundry", "apple")]
        digests = set()
        graph_digests = set()
        for i, (pa, pb) in enumerate(pairs):
            a, b = lease_for("producer", f"a{i}"), lease_for("consumer", f"b{i}")
            r = CapabilityDataflowVM(host_for(a, b, producer_provider=pa, consumer_provider=pb)).run(
                p, {"producer": a, "consumer": b}
            )
            digests.add(r.program_digest)
            graph_digests.add(r.execution_graph_digest)
        self.assertEqual(digests, {p.digest})
        # Provider/opaque-handle identity is excluded, so same semantic execution is stable.
        self.assertEqual(len(graph_digests), 1)

    def test_public_result_has_no_provider_identity(self):
        p = composed_program()
        a, b = lease_for("producer", "a"), lease_for("consumer", "b")
        result = CapabilityDataflowVM(host_for(a, b, producer_provider="apple", consumer_provider="chrome")).run(
            p, {"producer": a, "consumer": b}
        ).as_dict()
        self.assertFalse({"provider", "provider_id", "backend", "model", "opaque_handle"} & set(result))

    def test_provider_metadata_is_rejected(self):
        d = composed_program().as_dict()
        d["instructions"][4]["args"]["provider_id"] = "chrome"
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)

    def test_vendor_opcode_is_rejected(self):
        d = composed_program().as_dict()
        d["instructions"][4] = {"op": "chrome.prompt", "args": {}}
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)

    def test_return_must_be_verified(self):
        d = composed_program().as_dict()
        d["instructions"][-1] = {"op": "ret", "args": {"src": "%raw_transform"}}
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)

    def test_static_rejection_executes_zero_capabilities(self):
        d = composed_program().as_dict()
        d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%raw_extract"}
        p = CapabilityDataflowProgram.from_dict(d)
        a, b = lease_for("producer", "a"), lease_for("consumer", "b")
        host = host_for(a, b, producer_provider="apple", consumer_provider="chrome")
        with self.assertRaisesRegex(CapabilityDataflowError, "static_verification_failed"):
            CapabilityDataflowVM(host).run(p, {"producer": a, "consumer": b})
        self.assertEqual(host.invocations, 0)

    def test_malformed_ref_is_rejected(self):
        d = composed_program().as_dict()
        d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%verified_extract", "path": "value", "extra": 1}
        r = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(d))
        self.assertFalse(r.passed)
        self.assertTrue(any("malformed_dataflow_ref" in x for x in r.reasons))


if __name__ == "__main__":
    unittest.main()
