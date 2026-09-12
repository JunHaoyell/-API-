from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.publisher_identity_fixture import chain_for, task, trust_for
from experiments.release_freshness_fixture import (
    RELEASE_SCOPE,
    attach_release,
    make_release_registry,
    release_for,
    wire_persistent,
)
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.release_freshness import (
    PersistentReleaseFreshnessStore,
    ReleaseFreshnessError,
    ReleaseFreshnessStore,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM


class ReleaseFreshnessTests(unittest.TestCase):
    def test_first_release_establishes_floor(self):
        freshness = ReleaseFreshnessStore()
        reg, impl, _ = make_release_registry("v1", 1, freshness=freshness)
        self.assertEqual(NeuralCapabilityVM(reg).run(task(impl)).final_output, "2")
        self.assertEqual(freshness.floor("publisher.alpha", RELEASE_SCOPE).release_epoch, 1)

    def test_higher_release_advances_floor(self):
        freshness = ReleaseFreshnessStore()
        reg1, impl1, _ = make_release_registry("v1", 1, freshness=freshness)
        NeuralCapabilityVM(reg1).run(task(impl1))
        reg5, impl5, _ = make_release_registry("v5", 5, freshness=freshness)
        self.assertEqual(NeuralCapabilityVM(reg5).run(task(impl5)).final_output, "2")
        self.assertEqual(freshness.floor("publisher.alpha", RELEASE_SCOPE).release_epoch, 5)

    def test_old_valid_signed_release_is_rejected_before_loader(self):
        freshness = ReleaseFreshnessStore()
        reg5, impl5, _ = make_release_registry("v5", 5, freshness=freshness)
        NeuralCapabilityVM(reg5).run(task(impl5))
        reg1, impl1, _ = make_release_registry("v1", 1, freshness=freshness)
        before = reg1.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg1).run(task(impl1))
        self.assertEqual(cm.exception.status, "publisher_release_rollback")
        self.assertEqual(reg1.artifact_loaders.execution_calls - before, 0)

    def test_same_epoch_different_digest_is_equivocation(self):
        freshness = ReleaseFreshnessStore()
        reg5, impl5, _ = make_release_registry("v5", 5, freshness=freshness)
        NeuralCapabilityVM(reg5).run(task(impl5))
        regx, implx, _ = make_release_registry("v5-conflict", 5, freshness=freshness)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(regx).run(task(implx))
        self.assertEqual(cm.exception.status, "publisher_release_equivocation")

    def test_key_rotation_does_not_reset_release_floor(self):
        freshness = ReleaseFreshnessStore()
        reg5, impl5, _ = make_release_registry("v5", 5, freshness=freshness)
        NeuralCapabilityVM(reg5).run(task(impl5))
        reg6, impl6, _ = make_release_registry(
            "v6", 6, signer="alpha-new", trust_labels=("alpha-new",), freshness=freshness
        )
        self.assertEqual(NeuralCapabilityVM(reg6).run(task(impl6)).final_output, "2")
        reg4, impl4, _ = make_release_registry("v4", 4, freshness=freshness)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg4).run(task(impl4))
        self.assertEqual(cm.exception.status, "publisher_release_rollback")

    def test_tampering_signed_epoch_is_rejected(self):
        reg, impl, release = make_release_registry("v2", 2)
        reg.release_authorizations["candidate"] = replace(release, release_epoch=3)
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(cm.exception.status, "publisher_release_signature_invalid")

    def test_missing_release_envelope_is_rejected(self):
        reg = CapabilityRegistry()
        from experiments.publisher_identity_fixture import register_candidate
        impl = register_candidate(reg, "candidate", "v1")
        reg.publisher_trust = trust_for("alpha-old")
        reg.require_publisher_chain("candidate", chain_for(reg, impl))
        reg.freshness_enforced_implementations.add("candidate")
        reg.release_scopes["candidate"] = RELEASE_SCOPE
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(cm.exception.status, "publisher_release_missing")

    def test_failed_future_acquisition_does_not_raise_floor(self):
        with tempfile.TemporaryDirectory() as root:
            reg5, impl5, _ = make_release_registry("v5", 5)
            wire_persistent(reg5, impl5, root, tag="v5", install_all=True)
            NeuralCapabilityVM(reg5).run(task(impl5))
            self.assertEqual(reg5.release_freshness.floor("publisher.alpha", RELEASE_SCOPE).release_epoch, 5)

            reg6, impl6, _ = make_release_registry("v6", 6)
            broken = impl6.artifacts[-1].artifact_id
            wire_persistent(reg6, impl6, root, tag="v6", install_all=False, broken_artifact_id=broken)
            with self.assertRaises(ExecutionFailed):
                NeuralCapabilityVM(reg6).run(task(impl6))
            self.assertEqual(reg6.release_freshness.floor("publisher.alpha", RELEASE_SCOPE).release_epoch, 5)

            reg5b, impl5b, _ = make_release_registry("v5", 5)
            wire_persistent(reg5b, impl5b, root, tag="v5", install_all=True)
            self.assertEqual(NeuralCapabilityVM(reg5b).run(task(impl5b)).final_output, "2")

    def test_pending_recovery_finalizes_floor_only_if_generation_is_active(self):
        with tempfile.TemporaryDirectory() as root:
            reg, impl, release = make_release_registry("v5", 5)
            wire_persistent(reg, impl, root, tag="v5", install_all=True)
            reg.release_freshness.begin(release)
            # Not active: recovery must discard pending without raising the floor.
            PersistentReleaseFreshnessStore(root).recover(reg.bundle_publications)
            self.assertIsNone(PersistentReleaseFreshnessStore(root).floor("publisher.alpha", RELEASE_SCOPE))
            # Active generation + durable pending: recovery must finalize the floor.
            store = PersistentReleaseFreshnessStore(root)
            store.begin(release)
            reg.bundle_publications.publish(impl)
            recovered = PersistentReleaseFreshnessStore(root)
            recovered.recover(reg.bundle_publications)
            self.assertEqual(recovered.floor("publisher.alpha", RELEASE_SCOPE).release_epoch, 5)

    def test_corrupt_persisted_floor_fails_closed(self):
        with tempfile.TemporaryDirectory() as root:
            store = PersistentReleaseFreshnessStore(root)
            reg, impl, release = make_release_registry("v1", 1)
            floor_path = store._floor_path("publisher.alpha", RELEASE_SCOPE)
            floor_path.write_text('{"record_version":', encoding="utf-8")
            with self.assertRaises(ReleaseFreshnessError) as cm:
                store.check(release)
            self.assertEqual(cm.exception.status, "publisher_freshness_state_invalid")


if __name__ == "__main__":
    unittest.main()
