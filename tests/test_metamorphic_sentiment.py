from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from experiments.metamorphic_sentiment_live_probe import METAMORPHIC_CASES, _exactly_novel, metamorphic_program
from experiments.neural_execution_fixture import asset_payloads, build_registry, descriptors
from experiments.unified_sentiment_live_probe import _contract, _host, _managed_authorization, _native_candidate
from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowExecutionError, CapabilityDataflowVM


NONCE = "exp060-test"
PREPARE = {"availabilityAfterCreate": "available", "contextWindow": 4096}
READINESS = {"passed": True, "results": [
    {"text": "i love this excellent lesson", "expected": "positive", "label": "positive", "passed": True},
    {"text": "i hated this awful lesson", "expected": "negative", "label": "negative", "passed": True},
]}


def fixture(root: Path, handler):
    registry, _impl, _sources, _base, _coordinated, loader = build_registry(root)
    payloads = asset_payloads()
    for descriptor in descriptors(): registry.artifacts.install(descriptor, payloads[descriptor.artifact_id])
    contract = _contract(); candidate = _native_candidate(PREPARE, READINESS, NONCE)
    host = _host(registry, contract, _managed_authorization(registry), native_candidate=candidate, native_handler=handler, nonce=NONCE)
    return host, loader


class MetamorphicSentimentTests(unittest.TestCase):
    def test_all_pair_strings_are_exactly_novel(self):
        self.assertTrue(_exactly_novel())
        self.assertEqual(len(METAMORPHIC_CASES), 4)

    def test_program_contains_relation_but_no_expected_label(self):
        program = metamorphic_program(*METAMORPHIC_CASES[0])
        text = json.dumps(program.as_dict()).lower()
        self.assertNotIn("expected_label", text)
        self.assertNotIn('"type": "equals"', text)
        self.assertIn("equals_ref", text)

    def test_invariant_paraphrase_passes_without_ground_truth(self):
        with tempfile.TemporaryDirectory() as td:
            host, loader = fixture(Path(td), lambda _request: "positive")
            result = CapabilityDataflowVM(host, lease_resolver=host).run(
                metamorphic_program(*METAMORPHIC_CASES[0])
            )
            self.assertEqual(result.output, "positive")
            self.assertEqual(result.executed_invocations, 4)
            self.assertEqual(loader.inference_calls, 2)

    def test_polarity_reversal_passes_without_ground_truth(self):
        def handler(request):
            return "negative" if "rude" in request["payload"]["text"] else "positive"
        with tempfile.TemporaryDirectory() as td:
            host, _ = fixture(Path(td), handler)
            result = CapabilityDataflowVM(host, lease_resolver=host).run(
                metamorphic_program(*METAMORPHIC_CASES[2])
            )
            self.assertEqual(result.output, "negative")
            self.assertEqual(result.executed_invocations, 4)

    def test_wrong_relation_blocks_transformed_commit(self):
        with tempfile.TemporaryDirectory() as td:
            host, _ = fixture(Path(td), lambda _request: "positive")
            source, transformed, _ = METAMORPHIC_CASES[0]
            with self.assertRaises(CapabilityDataflowExecutionError) as cm:
                CapabilityDataflowVM(host, lease_resolver=host).run(
                    metamorphic_program(source, transformed, "not_equals_ref")
                )
            self.assertIn("not_equals_ref:mismatch", str(cm.exception))
            self.assertEqual(len(cm.exception.verified_register_digests), 1)
            self.assertEqual(cm.exception.failed_raw_register, "%transformed_raw")

    def test_forward_or_raw_relation_reference_is_rejected_statically(self):
        program = metamorphic_program(*METAMORPHIC_CASES[0])
        data = program.as_dict()
        data["instructions"][4]["args"]["rules"][1]["expected"]["$ref"] = "%transformed_raw"
        with tempfile.TemporaryDirectory() as td:
            host, _ = fixture(Path(td), lambda _request: "positive")
            with self.assertRaisesRegex(CapabilityDataflowError, "unverified_dataflow_forbidden"):
                CapabilityDataflowVM(host, lease_resolver=host).run(type(program).from_dict(data))


if __name__ == "__main__":
    unittest.main()
