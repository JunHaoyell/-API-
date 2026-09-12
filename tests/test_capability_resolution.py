from __future__ import annotations

import unittest

from experiments.capability_resolver_fixture import (
    CAPABILITY_ID,
    abstract_task,
    add_candidate,
    build_registry,
    signer,
    wrong_contract,
)
from vdnc_vm.release_freshness import ReleaseFloor
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM


class CapabilityResolutionTests(unittest.TestCase):
    def test_abstract_task_contains_no_implementation_identifier(self):
        step = abstract_task().steps[0]
        self.assertEqual(step.capability, CAPABILITY_ID)
        self.assertEqual(step.implementation_manifests, ())
        self.assertEqual(step.fallback_capabilities, ())

    def test_cached_candidate_beats_acquirable_candidate(self):
        reg = build_registry()
        add_candidate(reg, "impl.a.download", source=True)
        add_candidate(reg, "impl.z.cached", installed=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        step = report.steps["probe"]
        self.assertEqual(step.resolution_mode, "capability_resolver")
        self.assertEqual(step.selected_capability, "impl.z.cached")
        self.assertEqual(step.resolved_candidates[0], "impl.z.cached")

    def test_untrusted_candidate_is_excluded_before_execution(self):
        reg = build_registry()
        add_candidate(reg, "impl.a.untrusted", installed=True, trusted=False)
        add_candidate(reg, "impl.b.trusted", installed=True)
        before = reg.artifact_loaders.execution_calls
        report = NeuralCapabilityVM(reg).run(abstract_task())
        step = report.steps["probe"]
        self.assertEqual(step.selected_capability, "impl.b.trusted")
        self.assertIn(("impl.a.untrusted", "publisher_key_untrusted"), step.resolution_rejections)
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 1)

    def test_revoked_candidate_is_excluded_even_when_cached(self):
        reg = build_registry()
        add_candidate(reg, "impl.a.revoked", installed=True)
        add_candidate(reg, "impl.b.good", installed=True)
        reg.publisher_trust.revoke_key("publisher.vdnc.resolver", "resolver-2026a")
        # Install a separately trusted key for only the good candidate.
        alt = signer("alternate")
        reg.publisher_trust.trust_key(alt.publisher_id, alt.key_id, alt.public_key_bytes)
        impl = reg.implementation_manifests["impl.b.good"]
        from vdnc_vm.publisher_trust import SignedManifestChain
        chain = SignedManifestChain(
            capability=alt.sign("capability_manifest", reg.manifests["impl.b.good"].digest),
            implementation=alt.sign("implementation_manifest", impl.digest),
        )
        reg.publisher_chains["impl.b.good"] = chain
        release = alt.sign_release(
            release_scope=reg.release_scopes["impl.b.good"],
            implementation_id="impl.b.good",
            release_epoch=1,
            capability_manifest_sha256=reg.manifests["impl.b.good"].digest,
            implementation_manifest_sha256=impl.digest,
        )
        reg.release_authorizations["impl.b.good"] = release
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.revoked", "publisher_key_revoked"), report.steps["probe"].resolution_rejections)

    def test_wrong_capability_manifest_candidate_is_not_resolved(self):
        reg = build_registry()
        add_candidate(reg, "impl.a.wrong", installed=True, contract=wrong_contract())
        add_candidate(reg, "impl.b.good", installed=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.wrong", "capability_manifest_mismatch"), report.steps["probe"].resolution_rejections)

    def test_acquisition_failure_falls_back_to_next_resolved_candidate(self):
        reg = build_registry()
        add_candidate(reg, "impl.a.bad", source=True, bad_source=True)
        add_candidate(reg, "impl.b.good", source=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        step = report.steps["probe"]
        self.assertEqual(step.selected_capability, "impl.b.good")
        self.assertEqual(step.resolved_candidates[:2], ("impl.a.bad", "impl.b.good"))
        self.assertTrue(any(route.capability == "impl.a.bad" and route.action == "fallback" for route in step.routes))

    def test_no_eligible_candidate_fails_before_loader(self):
        reg = build_registry()
        add_candidate(reg, "impl.untrusted", installed=True, trusted=False)
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(cm.exception.status, "capability_resolution_failed")
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)

    def test_missing_artifact_without_source_is_excluded(self):
        reg = build_registry()
        add_candidate(reg, "impl.a.missing")
        add_candidate(reg, "impl.b.good", installed=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.missing", "artifact_unavailable"), report.steps["probe"].resolution_rejections)

    def test_resolver_order_is_deterministic_for_equal_candidates(self):
        reg = build_registry()
        add_candidate(reg, "impl.b", installed=True)
        add_candidate(reg, "impl.a", installed=True)
        resolved = reg.resolve_capability(CAPABILITY_ID, abstract_task().steps[0].capability_manifest)
        self.assertEqual(resolved.implementation_ids[:2], ("impl.a", "impl.b"))

    def test_release_rollback_candidate_is_excluded(self):
        reg = build_registry()
        impl, _, _, release = add_candidate(reg, "impl.a.old", installed=True, release_epoch=1)
        add_candidate(reg, "impl.b.good", installed=True)
        key = (release.publisher_id, release.release_scope)
        reg.release_freshness.floors[key] = ReleaseFloor(
            publisher_id=release.publisher_id,
            release_scope=release.release_scope,
            implementation_id=impl.implementation_id,
            release_epoch=2,
            implementation_manifest_sha256=impl.digest,
        )
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.old", "publisher_release_rollback"), report.steps["probe"].resolution_rejections)


if __name__ == "__main__":
    unittest.main()
