from __future__ import annotations

import unittest
from pathlib import Path

from experiments.capability_dataflow_fixture import lease_for
from experiments.capability_dataflow_live_probe import ChromeDataflowExecutor
from vdnc_vm.capability_dataflow import CapabilityDataflowError
from vdnc_vm.portable_capability import PortableCapabilityLease


class _FakePage:
    def __init__(self):
        self.calls = []

    def evaluate(self, script, arg=None):
        if "exp052Invoke" in script:
            self.calls.append(arg)
            stage = arg["stage"]
            return {"value": 7} if stage == "producer" else {"result": 7}
        if "exp052Diagnostics" in script:
            return {"invokes": self.calls}
        return None


class CapabilityDataflowLiveIsolationTests(unittest.TestCase):
    def test_executor_dispatches_distinct_capability_leases_to_distinct_stages(self):
        page = _FakePage()
        executor = ChromeDataflowExecutor(page)
        producer = lease_for("producer", "test-producer")
        consumer = lease_for("consumer", "test-consumer")

        self.assertEqual(executor.invoke(producer, {"payload": {}}), {"value": 7})
        self.assertEqual(executor.invoke(consumer, {"payload": {}}), {"result": 7})
        self.assertEqual(executor.call_stages, ["producer", "consumer"])
        self.assertEqual([c["stage"] for c in page.calls], ["producer", "consumer"])

    def test_unknown_capability_lease_rejected_before_browser_invocation(self):
        page = _FakePage()
        executor = ChromeDataflowExecutor(page)
        unknown = PortableCapabilityLease(
            capability_id="neural.unknown",
            contract_digest="c" * 64,
            semantic_profile_id="vdnc.unknown.v1",
            semantic_evidence_digest="e" * 64,
            opaque_handle="h" * 32,
        )
        with self.assertRaises(CapabilityDataflowError):
            executor.invoke(unknown, {"payload": {}})
        self.assertEqual(page.calls, [])

    def test_browser_probe_uses_independent_sessions(self):
        source = (Path(__file__).resolve().parents[1] / "browser/experiment052/app.js").read_text()
        self.assertIn("sessions: { producer: null, consumer: null }", source)
        self.assertIn("state.sessions.producer = await LanguageModel.create", source)
        self.assertIn("state.sessions.consumer = await LanguageModel.create", source)
        self.assertNotIn(".clone()", source)
        self.assertIn("state.sessions?.[stage]", source)
        self.assertNotIn("state.session.prompt", source)

    def test_execution_readiness_challenge_precedes_vm_capability_work(self):
        root = Path(__file__).resolve().parents[1]
        browser = (root / "browser/experiment052/app.js").read_text()
        probe = (root / "experiments/capability_dataflow_live_probe.py").read_text()
        self.assertIn("readinessSession", browser)
        self.assertIn("exp052ReadinessChallenge", browser)
        self.assertIn("offline_structured_readiness_challenge_failed", probe)
        self.assertLess(probe.index("exp052ReadinessChallenge"), probe.index('producer = lease_for("producer"'))

    def test_structured_path_matches_known_good_051_constraint_mode(self):
        source = (Path(__file__).resolve().parents[1] / "browser/experiment052/app.js").read_text()
        self.assertIn("responseConstraint", source)
        self.assertNotIn("omitResponseConstraintInput", source)


if __name__ == "__main__":
    unittest.main()
