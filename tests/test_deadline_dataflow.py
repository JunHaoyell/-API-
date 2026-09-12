from __future__ import annotations

import copy
import time
import unittest

from experiments.deadline_dataflow_fixture import deadline_program, execution_fixture
from experiments.parallel_dataflow_fixture import parallel_program
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM


class DeadlineDataflowTests(unittest.TestCase):
    def static(self, data):
        return CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data))

    def test_deadline_group_succeeds_before_deadline(self):
        program, leases, host = execution_fixture(deadline_ms=200, delays={"left": 0.02, "right": 0.02})
        result = CapabilityDataflowVM(host).run(program, leases)
        self.assertEqual(result.output, {"result": 7})
        self.assertEqual(host.max_active, 2)

    def test_timeout_returns_before_late_branch_finishes(self):
        program, leases, host = execution_fixture(deadline_ms=20, delays={"right": 0.15})
        started = time.monotonic()
        with self.assertRaisesRegex(CapabilityDataflowExecutionError, "runtime_parallel_deadline_exceeded:right") as caught:
            CapabilityDataflowVM(host).run(program, leases)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.10)
        self.assertNotIn("right", host.completed)
        frozen = caught.exception.as_dict()
        time.sleep(0.17)
        self.assertIn("right", host.completed)
        self.assertEqual(caught.exception.as_dict(), frozen)
        self.assertNotIn("consumer", host.started)

    def test_completed_sibling_is_not_committed_on_timeout(self):
        program, leases, host = execution_fixture(deadline_ms=20, delays={"right": 0.08})
        with self.assertRaises(CapabilityDataflowExecutionError) as caught:
            CapabilityDataflowVM(host).run(program, leases)
        self.assertIn("left", host.completed)
        self.assertEqual(caught.exception.verified_register_digests, {})
        time.sleep(0.09)

    def test_timeout_evidence_is_repeatable(self):
        evidence = []
        for _ in range(2):
            program, leases, host = execution_fixture(deadline_ms=10, delays={"right": 0.05})
            with self.assertRaises(CapabilityDataflowExecutionError) as caught:
                CapabilityDataflowVM(host).run(program, leases)
            evidence.append(caught.exception.as_dict())
            time.sleep(0.06)
        self.assertEqual(evidence[0], evidence[1])

    def test_success_evidence_ignores_completion_order(self):
        results = []
        for delays in ({"left": 0.03}, {"right": 0.03}):
            program, leases, host = execution_fixture(deadline_ms=100, delays=delays)
            results.append(CapabilityDataflowVM(host).run(program, leases).as_dict())
        self.assertEqual(results[0], results[1])

    def test_v04_parallel_program_remains_supported(self):
        self.assertTrue(CapabilityDataflowStaticVerifier().verify(parallel_program()).passed)

    def test_deadline_opcode_requires_v05(self):
        data = deadline_program().as_dict(); data["version"] = "vdnc-cap-isa/0.4"
        self.assertTrue(any("opcode_requires_v0.5" in reason for reason in self.static(data).reasons))

    def test_deadline_range_is_enforced(self):
        for value in (0, -1, True, 600_001, "20"):
            with self.subTest(value=value):
                data = deadline_program().as_dict(); data["instructions"][3]["args"]["deadline_ms"] = value
                self.assertTrue(any("parallel_deadline_invalid" in reason for reason in self.static(data).reasons))

    def test_deadline_field_required(self):
        data = deadline_program().as_dict(); del data["instructions"][3]["args"]["deadline_ms"]
        self.assertTrue(any("invalid_parallel_shape" in reason for reason in self.static(data).reasons))

    def test_provider_metadata_still_rejected(self):
        data = deadline_program().as_dict(); data["instructions"][3]["args"]["branches"][0]["backend"] = "browser"
        self.assertTrue(any("provider_or_transport_metadata_forbidden" in reason for reason in self.static(data).reasons))

    def test_static_failure_runs_zero_branches(self):
        data = deadline_program().as_dict(); data["instructions"][3]["args"]["deadline_ms"] = 0
        program = CapabilityDataflowProgram.from_dict(data); _, leases, host = execution_fixture()
        with self.assertRaises(Exception):
            CapabilityDataflowVM(host).run(program, leases)
        self.assertEqual(host.invocations, 0)

    def test_adapter_fence_token_mismatch_fails_closed(self):
        program, leases, _host = execution_fixture()

        class BadFenceAdapter:
            def invoke_many_deadline(self, entries, deadline_ms, fence_token):
                return {"fence_token": "stale-epoch", "outputs": {"left": {"value": 3}, "right": {"value": 4}}, "timed_out": [], "errors": {}}

            def invoke(self, lease, request):
                raise AssertionError("consumer must not run")

        with self.assertRaisesRegex(CapabilityDataflowExecutionError, "runtime_parallel_failed:left,right") as caught:
            CapabilityDataflowVM(BadFenceAdapter()).run(program, leases)
        self.assertEqual(caught.exception.verified_register_digests, {})


if __name__ == "__main__":
    unittest.main()
