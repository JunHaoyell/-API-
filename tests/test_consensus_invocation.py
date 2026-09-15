from __future__ import annotations

import hashlib
import json
import unittest

from experiments.unified_capability_fixture import execution_fixture
from vdnc_vm.capability_dataflow import (
    CapabilityDataflowError,
    CapabilityDataflowExecutionError,
    CapabilityDataflowProgram,
    CapabilityDataflowVM,
)


def _sha(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def consensus_program(base: CapabilityDataflowProgram, *, rules=None, min_witnesses=2, min_route_classes=2):
    data = base.as_dict()
    data["version"] = "vdnc-cap-isa/0.6"
    data["instructions"][1] = {
        "op": "cap.invoke.consensus",
        "args": {
            "lease": "%lease",
            "dst": "%raw",
            "request": {"payload": {"prompt": "Classify this previously unseen request."}},
            "min_witnesses": min_witnesses,
            "min_route_classes": min_route_classes,
        },
    }
    data["instructions"][2]["args"]["rules"] = rules or [
        {"type": "json_object"},
        {"type": "exact_keys", "value": ["value"]},
        {"type": "field_equals", "path": "value", "value": 7},
    ]
    return CapabilityDataflowProgram.from_dict(data)


class ConsensusInvocationTests(unittest.TestCase):
    def test_native_and_signed_managed_agreement_commits_raw_then_verified(self):
        base, host, registry = execution_fixture(include_native=True)
        program = consensus_program(base)
        result = CapabilityDataflowVM(host, lease_resolver=host).run(program)
        self.assertEqual(result.output, {"value": 7})
        self.assertEqual(result.executed_invocations, 2)
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)
        self.assertEqual(host.consensus_audit[-1]["witness_count"], 2)
        self.assertEqual(host.consensus_audit[-1]["route_class_count"], 2)

    def test_cross_route_disagreement_fails_closed_with_no_verified_value(self):
        base, host, registry = execution_fixture(
            include_native=True,
            managed=({"name": "impl.disagrees", "source": True, "output": {"value": 8}},),
        )
        with self.assertRaises(CapabilityDataflowExecutionError) as cm:
            CapabilityDataflowVM(host, lease_resolver=host).run(consensus_program(base))
        self.assertIn("unified_consensus_disagreement", str(cm.exception))
        self.assertEqual(cm.exception.executed_invocations, 2)
        self.assertEqual(cm.exception.verified_register_digests, {})
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)

    def test_native_only_is_insufficient_for_two_route_classes(self):
        base, host, registry = execution_fixture(include_native=True, managed=())
        with self.assertRaises(CapabilityDataflowExecutionError) as cm:
            CapabilityDataflowVM(host, lease_resolver=host).run(consensus_program(base))
        self.assertIn("unified_consensus_insufficient", str(cm.exception))
        self.assertEqual(cm.exception.executed_invocations, 1)
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_managed_only_is_insufficient_for_two_route_classes(self):
        base, host, registry = execution_fixture(include_native=False)
        with self.assertRaises(CapabilityDataflowExecutionError) as cm:
            CapabilityDataflowVM(host, lease_resolver=host).run(consensus_program(base))
        self.assertIn("unified_consensus_insufficient", str(cm.exception))
        self.assertEqual(cm.exception.executed_invocations, 1)
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)

    def test_two_managed_implementations_are_still_one_route_class(self):
        base, host, registry = execution_fixture(
            include_native=False,
            managed=(
                {"name": "impl.managed.a", "source": True},
                {"name": "impl.managed.b", "source": True},
            ),
        )
        program = consensus_program(base, min_witnesses=2, min_route_classes=2)
        with self.assertRaises(CapabilityDataflowExecutionError) as cm:
            CapabilityDataflowVM(host, lease_resolver=host).run(program)
        self.assertIn("unified_consensus_insufficient", str(cm.exception))
        self.assertEqual(cm.exception.executed_invocations, 2)
        self.assertEqual(registry.artifact_loaders.execution_calls, 2)

    def test_forged_fence_or_counts_are_rejected_by_vm(self):
        base, real_host, _ = execution_fixture(include_native=True)
        program = consensus_program(base)
        for stale_fence, count in ((True, 2), (False, 99)):
            with self.subTest(stale_fence=stale_fence, count=count):
                class ForgedHost:
                    resolve = real_host.resolve

                    @staticmethod
                    def invoke_consensus(_lease, request, _witnesses, _classes, fence):
                        output = {"value": 7}
                        return {
                            "fence_token": "stale-fence" if stale_fence else fence,
                            "output": output,
                            "witness_count": count,
                            "route_class_count": count,
                            "attempted_witnesses": count,
                            "agreement_digest": _sha({
                                "request_digest": _sha(request),
                                "output_digest": _sha(output),
                                "witness_count": count,
                                "route_class_count": count,
                            }),
                        }

                with self.assertRaisesRegex(CapabilityDataflowExecutionError, "consensus_outcome_invalid"):
                    CapabilityDataflowVM(ForgedHost(), lease_resolver=ForgedHost()).run(program)

    def test_forged_agreement_digest_is_rejected_by_vm(self):
        base, real_host, _ = execution_fixture(include_native=True)
        program = consensus_program(base)

        class ForgedHost:
            resolve = real_host.resolve

            @staticmethod
            def invoke_consensus(_lease, _request, _witnesses, _classes, fence):
                return {
                    "fence_token": fence,
                    "output": {"value": 7},
                    "witness_count": 2,
                    "route_class_count": 2,
                    "attempted_witnesses": 2,
                    "agreement_digest": "0" * 64,
                }

        with self.assertRaisesRegex(CapabilityDataflowExecutionError, "agreement_digest_mismatch"):
            CapabilityDataflowVM(ForgedHost(), lease_resolver=ForgedHost()).run(program)

    def test_consensus_raw_value_cannot_return_before_cap_verify(self):
        base, host, _ = execution_fixture(include_native=True)
        data = consensus_program(base).as_dict()
        data["instructions"] = [data["instructions"][0], data["instructions"][1], {
            "op": "ret", "args": {"src": "%raw"},
        }]
        with self.assertRaisesRegex(CapabilityDataflowError, "return_requires_verified_value"):
            CapabilityDataflowVM(host, lease_resolver=host).run(CapabilityDataflowProgram.from_dict(data))

    def test_static_verifier_rejects_invalid_consensus_thresholds(self):
        base, host, _ = execution_fixture(include_native=True)
        for witnesses, classes in ((1, 2), (2, 1), (2, 3), (True, 2), (9, 2)):
            with self.subTest(witnesses=witnesses, classes=classes):
                program = consensus_program(base, min_witnesses=witnesses, min_route_classes=classes)
                with self.assertRaisesRegex(CapabilityDataflowError, "static_verification_failed"):
                    CapabilityDataflowVM(host, lease_resolver=host).run(program)

    def test_public_program_and_result_remain_route_identity_free(self):
        base, host, _ = execution_fixture(include_native=True)
        program = consensus_program(base)
        result = CapabilityDataflowVM(host, lease_resolver=host).run(program)
        public = json.dumps({"program": program.as_dict(), "result": result.as_dict()}).lower()
        for term in ("provider", "model", "backend", "chrome", "impl.", "opaque_handle"):
            self.assertNotIn(term, public)

    def test_one_of_uses_strict_json_equality(self):
        base, host, _ = execution_fixture(include_native=True)
        program = consensus_program(base, rules=[{"type": "one_of", "value": [True, False]}])
        with self.assertRaisesRegex(CapabilityDataflowExecutionError, "one_of:mismatch"):
            CapabilityDataflowVM(host, lease_resolver=host).run(program)


if __name__ == "__main__":
    unittest.main()
