from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from experiments.consensus_sentiment_live_probe import NOVEL_EVAL, _is_exactly_novel, consensus_program
from experiments.neural_execution_fixture import asset_payloads, build_registry, descriptors
from experiments.unified_sentiment_live_probe import (
    _contract, _host, _managed_authorization, _native_candidate,
)
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowVM


NONCE = "exp059-test-nonce"
PREPARE = {"availabilityAfterCreate": "available", "contextWindow": 4096}
READINESS = {
    "passed": True,
    "results": [
        {"text": "i love this excellent lesson", "expected": "positive", "label": "positive", "passed": True},
        {"text": "i hated this awful lesson", "expected": "negative", "label": "negative", "passed": True},
    ],
}


def registry_at(root: Path):
    registry, _impl, _sources, _base, _coordinated, loader = build_registry(root)
    payloads = asset_payloads()
    for descriptor in descriptors():
        registry.artifacts.install(descriptor, payloads[descriptor.artifact_id])
    return registry, loader


class ConsensusSentimentTests(unittest.TestCase):
    def test_novel_corpus_is_absent_from_training_and_prior_frozen_eval(self):
        self.assertTrue(_is_exactly_novel())
        self.assertEqual(len(NOVEL_EVAL), 8)

    def test_program_has_label_domain_but_no_case_specific_expected_answer(self):
        positive = consensus_program(NOVEL_EVAL[0][0])
        negative = consensus_program(NOVEL_EVAL[-1][0])
        for program in (positive, negative):
            self.assertEqual(program.instructions[2].args["rules"], [
                {"type": "one_of", "value": ["positive", "negative"]}
            ])
            self.assertNotIn("expected", json.dumps(program.as_dict()).lower())

    def test_real_mlp_and_native_fixture_agreement_requires_two_executions(self):
        with tempfile.TemporaryDirectory() as td:
            registry, loader = registry_at(Path(td))
            contract = _contract()
            candidate = _native_candidate(PREPARE, READINESS, NONCE)
            host = _host(
                registry, contract, _managed_authorization(registry),
                native_candidate=candidate, native_handler=lambda _request: "positive", nonce=NONCE,
            )
            result = CapabilityDataflowVM(host, lease_resolver=host).run(
                consensus_program("the feedback was excellent and useful")
            )
            self.assertEqual(result.output, "positive")
            self.assertEqual(result.executed_invocations, 2)
            self.assertEqual(loader.inference_calls, 1)

    def test_real_mlp_disagreement_has_zero_verified_commits(self):
        with tempfile.TemporaryDirectory() as td:
            registry, loader = registry_at(Path(td))
            contract = _contract()
            candidate = _native_candidate(PREPARE, READINESS, NONCE)
            host = _host(
                registry, contract, _managed_authorization(registry),
                native_candidate=candidate, native_handler=lambda _request: "negative", nonce=NONCE,
            )
            with self.assertRaises(CapabilityDataflowExecutionError) as cm:
                CapabilityDataflowVM(host, lease_resolver=host).run(
                    consensus_program("the feedback was excellent and useful")
                )
            self.assertIn("unified_consensus_disagreement", str(cm.exception))
            self.assertEqual(cm.exception.verified_register_digests, {})
            self.assertEqual(cm.exception.executed_invocations, 2)
            self.assertEqual(loader.inference_calls, 1)


if __name__ == "__main__":
    unittest.main()
