from __future__ import annotations

import json
import unittest
from dataclasses import replace

from experiments.unified_capability_fixture import execution_fixture, run_vm
from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowProgram
from vdnc_vm.portable_capability import PortableCapabilityLease
from vdnc_vm.unified_capability import UnifiedCapabilityError


class UnifiedCapabilityTests(unittest.TestCase):
    def test_same_program_runs_on_verified_native_route(self):
        program, host, registry = execution_fixture(include_native=True)
        result = run_vm(program, host)
        self.assertEqual(result.output, {"value": 7})
        self.assertEqual(host.invocation_audit[-1]["route"], "native")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_same_program_downloads_and_runs_signed_managed_route(self):
        program, host, registry = execution_fixture(include_native=False)
        self.assertEqual(len(registry.artifacts.payloads), 0)
        result = run_vm(program, host)
        self.assertEqual(result.output, {"value": 7})
        self.assertEqual(host.invocation_audit[-1]["route"], "managed")
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)
        self.assertEqual(len(registry.artifacts.payloads), 1)

    def test_native_failure_falls_back_to_signed_managed_route(self):
        program, host, registry = execution_fixture(include_native=True, native_fails=True)
        result = run_vm(program, host)
        self.assertEqual(result.output, {"value": 7})
        self.assertEqual(host.invocation_audit[-1]["route"], "managed")
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)

    def test_invalid_native_evidence_falls_back_before_invocation(self):
        program, host, _ = execution_fixture(include_native=True, native_valid=False)
        result = run_vm(program, host)
        self.assertEqual(result.output, {"value": 7})
        self.assertEqual(host.last_bind_audit["preferred_route"], "managed")

    def test_bad_managed_download_falls_back_to_next_verified_candidate(self):
        program, host, registry = execution_fixture(
            include_native=False,
            managed=(
                {"name": "impl.a.bad", "source": True, "bad_source": True},
                {"name": "impl.b.good", "source": True},
            ),
        )
        result = run_vm(program, host)
        self.assertEqual(result.output, {"value": 7})
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)

    def test_untrusted_managed_candidate_is_rejected_before_download(self):
        program, host, registry = execution_fixture(
            include_native=False,
            managed=(
                {"name": "impl.a.untrusted", "source": True, "trusted": False},
                {"name": "impl.b.good", "source": True},
            ),
        )
        result = run_vm(program, host)
        self.assertEqual(result.output, {"value": 7})
        self.assertIn(("impl.a.untrusted", "publisher_key_untrusted"), host.last_bind_audit["managed_rejected"])
        self.assertEqual(len(registry.artifacts.payloads), 1)

    def test_no_verified_route_rejects_at_bind_with_zero_execution(self):
        program, host, registry = execution_fixture(include_native=False, managed=())
        with self.assertRaisesRegex(CapabilityDataflowError, "capability_bind_unresolved"):
            run_vm(program, host)
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_slot_contract_tampering_is_rejected(self):
        program, host, _ = execution_fixture(include_native=False)
        data = program.as_dict()
        data["slots"][0]["contract_digest"] = "0" * 64
        with self.assertRaises(UnifiedCapabilityError) as cm:
            run_vm(CapabilityDataflowProgram.from_dict(data), host)
        self.assertEqual(cm.exception.status, "unified_contract_digest_mismatch")

    def test_altered_lease_is_rejected(self):
        program, host, _ = execution_fixture(include_native=False)
        slot = program.slots[0]
        lease = host.resolve(slot)
        self.assertIsNotNone(lease)
        altered = PortableCapabilityLease(
            lease.capability_id,
            lease.contract_digest,
            lease.semantic_profile_id,
            lease.semantic_evidence_digest,
            "0" * 32,
        )
        with self.assertRaises(UnifiedCapabilityError) as cm:
            host.invoke(altered, {"payload": {}})
        self.assertEqual(cm.exception.status, "unified_lease_invalid")

    def test_bound_managed_manifest_cannot_be_swapped_before_invoke(self):
        program, host, registry = execution_fixture(include_native=False)
        lease = host.resolve(program.slots[0])
        self.assertIsNotNone(lease)
        original = registry.implementation_manifests["impl.download"]
        registry.implementation_manifests["impl.download"] = replace(
            original, loader_id="vdnc.bundle-json-output/v1"
        )
        with self.assertRaises(UnifiedCapabilityError) as cm:
            host.invoke(lease, {"payload": {"prompt": "test"}})
        self.assertEqual(cm.exception.status, "unified_invoke_failed")
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_publisher_revocation_after_bind_is_rechecked_at_invoke(self):
        program, host, registry = execution_fixture(include_native=False)
        lease = host.resolve(program.slots[0])
        registry.publisher_trust.revoke_key("publisher.vdnc.unified", "unified-2026a")
        with self.assertRaises(UnifiedCapabilityError):
            host.invoke(lease, {"payload": {"prompt": "test"}})
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_missing_managed_semantic_authorization_rejects_before_download(self):
        program, host, registry = execution_fixture(include_native=False)
        spec = host._specs[program.slots[0].capability_id]
        spec.managed_semantic_authorizations.clear()
        with self.assertRaisesRegex(CapabilityDataflowError, "capability_bind_unresolved"):
            run_vm(program, host)
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)
        self.assertIn(
            ("impl.download", "managed_semantic_evidence_missing"),
            host.last_bind_audit["managed_rejected"],
        )

    def test_wrong_managed_semantic_profile_rejects_before_download(self):
        program, host, registry = execution_fixture(include_native=False)
        spec = host._specs[program.slots[0].capability_id]
        authorization = spec.managed_semantic_authorizations["impl.download"]
        spec.managed_semantic_authorizations["impl.download"] = replace(
            authorization,
            evidence=replace(authorization.evidence, semantic_profile_id="other.profile"),
        )
        with self.assertRaisesRegex(CapabilityDataflowError, "capability_bind_unresolved"):
            run_vm(program, host)
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_managed_semantic_evidence_drift_after_bind_is_rechecked(self):
        program, host, registry = execution_fixture(include_native=False)
        lease = host.resolve(program.slots[0])
        spec = host._specs[program.slots[0].capability_id]
        authorization = spec.managed_semantic_authorizations["impl.download"]
        spec.managed_semantic_authorizations["impl.download"] = replace(
            authorization,
            evidence=replace(authorization.evidence, checks={"semantic_invariant": False}),
        )
        with self.assertRaises(UnifiedCapabilityError):
            host.invoke(lease, {"payload": {"prompt": "test"}})
        self.assertEqual(registry.artifact_loaders.execution_calls, 0)

    def test_native_evidence_drift_after_bind_falls_back_to_managed(self):
        program, host, registry = execution_fixture(include_native=True)
        lease = host.resolve(program.slots[0])
        route = host._routes[lease.opaque_handle]
        route.native_candidate.semantic_evidence.checks["semantic_invariant"] = False
        output = host.invoke(lease, {"payload": {"prompt": "test"}})
        self.assertEqual(output, {"value": 7})
        self.assertEqual(host.invocation_audit[-1]["route"], "managed")
        self.assertEqual(registry.artifact_loaders.execution_calls, 1)

    def test_program_and_public_result_are_route_blind(self):
        native_program, native_host, _ = execution_fixture(include_native=True)
        managed_program, managed_host, _ = execution_fixture(include_native=False)
        self.assertEqual(native_program.digest, managed_program.digest)
        native_result = run_vm(native_program, native_host).as_dict()
        managed_result = run_vm(managed_program, managed_host).as_dict()
        self.assertEqual(native_result, managed_result)
        public = json.dumps({"program": native_program.as_dict(), "result": native_result}).lower()
        for term in ("provider", "model", "backend", "chrome", "impl.download", "opaque_handle"):
            self.assertNotIn(term, public)

    def test_external_lease_compatibility_is_preserved(self):
        from experiments.capability_dataflow_fixture import composed_program, host_for, lease_for
        from vdnc_vm.capability_dataflow import CapabilityDataflowVM
        old_program = composed_program()
        a, b = lease_for("producer", "a"), lease_for("consumer", "b")
        result = CapabilityDataflowVM(host_for(a, b, producer_provider="a", consumer_provider="b")).run(
            old_program, {"producer": a, "consumer": b}
        )
        self.assertEqual(result.output, {"result": 7})


if __name__ == "__main__":
    unittest.main()
