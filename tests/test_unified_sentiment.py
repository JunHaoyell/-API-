from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from experiments.neural_execution_fixture import (
    IMPLEMENTATION_ID, asset_payloads, build_registry, descriptors,
)
from experiments.unified_sentiment_live_probe import (
    _contract, _host, _managed_authorization, _native_candidate, _program,
)
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowVM


NONCE = "exp058-test-nonce"
PREPARE = {"availabilityAfterCreate": "available", "contextWindow": 4096}
READINESS = {
    "passed": True,
    "results": [
        {"text": "i love this excellent lesson", "expected": "positive", "label": "positive", "passed": True},
        {"text": "i hated this awful lesson", "expected": "negative", "label": "negative", "passed": True},
    ],
}


def _registry(root: Path):
    registry, _impl, _sources, _base, _coordinated, loader = build_registry(root)
    payloads = asset_payloads()
    for descriptor in descriptors():
        registry.artifacts.install(descriptor, payloads[descriptor.artifact_id])
    return registry, loader


class UnifiedSentimentTests(unittest.TestCase):
    def test_same_bytecode_and_graph_on_native_and_managed_routes(self):
        with tempfile.TemporaryDirectory() as td:
            registry, loader = _registry(Path(td))
            contract = _contract()
            authorization = _managed_authorization(registry)
            candidate = _native_candidate(PREPARE, READINESS, NONCE)
            native = _host(
                registry, contract, authorization,
                native_candidate=candidate,
                native_handler=lambda request: "positive",
                nonce=NONCE,
            )
            managed = _host(registry, contract, authorization, nonce=NONCE)
            program = _program(contract, "excellent helpful feedback", "positive")
            native_result = CapabilityDataflowVM(native, lease_resolver=native).run(program)
            self.assertEqual(loader.inference_calls, 0)
            managed_result = CapabilityDataflowVM(managed, lease_resolver=managed).run(program)
            self.assertEqual(native_result.as_dict(), managed_result.as_dict())
            self.assertEqual(native.invocation_audit[-1]["route"], "native")
            self.assertEqual(managed.invocation_audit[-1]["route"], "managed")
            self.assertEqual(loader.inference_calls, 1)

    def test_native_runtime_failure_uses_signed_managed_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            registry, loader = _registry(Path(td))
            contract = _contract()
            candidate = _native_candidate(PREPARE, READINESS, NONCE)
            def broken(_request):
                raise RuntimeError("native provider failed")
            host = _host(
                registry, contract, _managed_authorization(registry),
                native_candidate=candidate, native_handler=broken, nonce=NONCE,
            )
            result = CapabilityDataflowVM(host, lease_resolver=host).run(
                _program(contract, "excellent helpful feedback", "positive")
            )
            self.assertEqual(result.output, "positive")
            self.assertEqual(host.invocation_audit[-1]["route"], "managed")
            self.assertEqual(loader.inference_calls, 1)

    def test_wrong_native_label_fails_verification_without_commit(self):
        with tempfile.TemporaryDirectory() as td:
            registry, loader = _registry(Path(td))
            contract = _contract()
            candidate = _native_candidate(PREPARE, READINESS, NONCE)
            host = _host(
                registry, contract, _managed_authorization(registry),
                native_candidate=candidate, native_handler=lambda request: "negative", nonce=NONCE,
            )
            with self.assertRaises(CapabilityDataflowExecutionError) as cm:
                CapabilityDataflowVM(host, lease_resolver=host).run(
                    _program(contract, "excellent helpful feedback", "positive")
                )
            self.assertIn("equals:mismatch", str(cm.exception))
            self.assertEqual(cm.exception.verified_register_digests, {})
            self.assertEqual(loader.inference_calls, 0)

    def test_forged_readiness_summary_does_not_admit_native_route(self):
        fake = dict(READINESS)
        fake["results"] = [dict(READINESS["results"][0]), dict(READINESS["results"][1])]
        fake["results"][1]["label"] = "positive"
        candidate = _native_candidate(PREPARE, fake, NONCE)
        self.assertFalse(candidate.semantic_evidence.passed)
        self.assertFalse(candidate.native_attestation.challenge.passed)

    def test_managed_publisher_revocation_after_bind_blocks_inference(self):
        with tempfile.TemporaryDirectory() as td:
            registry, loader = _registry(Path(td))
            contract = _contract()
            host = _host(registry, contract, _managed_authorization(registry), nonce=NONCE)
            program = _program(contract, "excellent helpful feedback", "positive")
            lease = host.resolve(program.slots[0])
            registry.publisher_trust.revoke_key("publisher.vdnc.reference", "reference-2026a")
            with self.assertRaisesRegex(Exception, "all verified native and managed routes failed"):
                host.invoke(lease, {"payload": {"text": "excellent helpful feedback"}})
            self.assertEqual(loader.inference_calls, 0)

    def test_public_bytecode_contains_no_route_identity(self):
        program = _program(_contract(), "excellent helpful feedback", "positive")
        text = json.dumps(program.as_dict(), sort_keys=True).lower()
        for word in ("chrome", "model", "backend", IMPLEMENTATION_ID, "opaque_handle"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
