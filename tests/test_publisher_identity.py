from __future__ import annotations

import json
import unittest
from dataclasses import replace

from experiments.publisher_identity_fixture import (
    attach,
    build_registry,
    chain_for,
    forged,
    register_candidate,
    signers,
    task,
    trust_for,
)
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.publisher_trust import (
    PublisherTrustError,
    SignedDigestEnvelope,
    SignedManifestChain,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM


class PublisherIdentityTests(unittest.TestCase):
    def test_valid_same_publisher_chain_executes(self):
        reg, impl = build_registry()
        attach(reg, impl, chain_for(reg, impl), trust_for("alpha-old"))
        before = reg.artifact_loaders.execution_calls
        out = NeuralCapabilityVM(reg).run(task(impl)).final_output
        self.assertEqual(out, "2")
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 1)
        self.assertEqual(reg.publisher_trust.verified_chains, 1)

    def test_missing_chain_stops_before_loader(self):
        reg, impl = build_registry()
        reg.publisher_enforced_implementations.add("candidate")
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)
        self.assertEqual(cm.exception.status, "publisher_chain_missing")

    def test_untrusted_key_stops_before_loader(self):
        reg, impl = build_registry()
        attach(reg, impl, chain_for(reg, impl), trust_for())
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)
        self.assertEqual(cm.exception.status, "publisher_key_untrusted")

    def test_forged_signature_stops_before_loader(self):
        reg, impl = build_registry()
        chain = chain_for(reg, impl)
        chain = replace(chain, implementation=forged(chain.implementation))
        attach(reg, impl, chain, trust_for("alpha-old"))
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)
        self.assertEqual(cm.exception.status, "publisher_signature_invalid")

    def test_type_confusion_is_rejected(self):
        reg, impl = build_registry()
        chain = chain_for(reg, impl, capability_type="implementation_manifest")
        attach(reg, impl, chain, trust_for("alpha-old"))
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(cm.exception.status, "publisher_signature_type_mismatch")

    def test_cross_publisher_chain_is_rejected_even_when_both_keys_trusted(self):
        reg, impl = build_registry()
        chain = chain_for(reg, impl, capability_signer="alpha-old", implementation_signer="beta")
        attach(reg, impl, chain, trust_for("alpha-old", "beta"))
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(task(impl))
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)
        self.assertEqual(cm.exception.status, "publisher_chain_mismatch")

    def test_rotated_key_for_same_publisher_is_accepted(self):
        reg, impl = build_registry()
        chain = chain_for(reg, impl, capability_signer="alpha-old", implementation_signer="alpha-new")
        attach(reg, impl, chain, trust_for("alpha-old", "alpha-new"))
        self.assertEqual(NeuralCapabilityVM(reg).run(task(impl)).final_output, "2")

    def test_revocation_applies_to_already_active_cached_bundle(self):
        reg, impl = build_registry()
        trust = trust_for("alpha-old")
        attach(reg, impl, chain_for(reg, impl), trust)
        vm = NeuralCapabilityVM(reg)
        self.assertEqual(vm.run(task(impl)).final_output, "2")
        before = reg.artifact_loaders.execution_calls
        trust.revoke_key("publisher.alpha", "alpha-2026a")
        with self.assertRaises(ExecutionFailed) as cm:
            vm.run(task(impl))
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)
        self.assertEqual(cm.exception.status, "publisher_key_revoked")

    def test_signed_envelope_round_trip_is_strict(self):
        reg, impl = build_registry()
        env = chain_for(reg, impl).capability
        self.assertEqual(SignedDigestEnvelope.from_dict(env.as_dict()), env)
        malformed = env.as_dict(); malformed["extra"] = True
        with self.assertRaises(PublisherTrustError):
            SignedDigestEnvelope.from_dict(malformed)

    def test_invalid_primary_publisher_can_fallback_to_trusted_implementation(self):
        reg = CapabilityRegistry()
        primary = register_candidate(reg, "primary", "v1")
        alternate = register_candidate(reg, "alternate", "v2")
        reg.publisher_trust = trust_for("alpha-old")
        reg.require_publisher_chain("primary", chain_for(reg, primary, capability_signer="unknown", implementation_signer="unknown"))
        reg.require_publisher_chain("alternate", chain_for(reg, alternate))
        before = reg.artifact_loaders.execution_calls
        report = NeuralCapabilityVM(reg).run(task(primary, fallback_impls=(alternate,)))
        self.assertEqual(report.final_output, "2")
        self.assertEqual(report.steps["probe"].selected_capability, "alternate")
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 1)


if __name__ == "__main__":
    unittest.main()
