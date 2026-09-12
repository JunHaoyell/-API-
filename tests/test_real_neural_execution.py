import hashlib
import json
import tempfile
import unittest
from types import SimpleNamespace

from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from experiments.neural_execution_fixture import (
    ASSET_ROOT,
    KEY_ID,
    PUBLISHER_ID,
    asset_payloads,
    build_registry,
    descriptors,
    frozen_eval,
    task,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactSnapshot, MLPTextClassifierLoader, build_default_artifact_loader_registry
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM


def behavior_for(payloads):
    def behavior(index, path, headers):
        del index, headers
        if path == "/model":
            return ResponseSpec(200, payloads["artifact:exp035:model"], {"ETag": '"model-v1"'})
        if path == "/tokenizer":
            return ResponseSpec(200, payloads["artifact:exp035:tokenizer"], {"ETag": '"tokenizer-v1"'})
        return ResponseSpec(404, b"")
    return behavior


def urls(server):
    return {
        "artifact:exp035:model": server.url("/model"),
        "artifact:exp035:tokenizer": server.url("/tokenizer"),
    }


class RealNeuralExecutionTests(unittest.TestCase):
    def test_model_card_digests_match_frozen_neural_artifacts(self):
        card = json.loads((ASSET_ROOT / "model-card.json").read_text("utf-8"))
        payloads = asset_payloads()
        self.assertEqual(card["model_sha256"], "sha256:" + hashlib.sha256(payloads["artifact:exp035:model"]).hexdigest())
        self.assertEqual(card["tokenizer_sha256"], "sha256:" + hashlib.sha256(payloads["artifact:exp035:tokenizer"]).hexdigest())
        self.assertTrue(card["not_for_quality_claims"])

    def test_frozen_eval_is_computed_by_real_mlp_forward_pass(self):
        payloads = asset_payloads(); model_desc, tokenizer_desc = descriptors()
        loaders = build_default_artifact_loader_registry()
        loader = loaders.loaders["vdnc.mlp-text-classifier/v1"]
        self.assertIsInstance(loader, MLPTextClassifierLoader)
        for text, expected in frozen_eval():
            with self.subTest(text=text):
                output = loaders.execute(
                    "vdnc.mlp-text-classifier/v1",
                    (
                        ArtifactSnapshot(model_desc, payloads[model_desc.artifact_id]),
                        ArtifactSnapshot(tokenizer_desc, payloads[tokenizer_desc.artifact_id]),
                    ),
                    SimpleNamespace(input={"text": text}),
                    {},
                    [],
                )
                self.assertEqual(output, expected)
        self.assertEqual(loader.inference_calls, len(frozen_eval()))
        self.assertEqual(len(loader.last_logits), 2)

    def test_neural_result_depends_on_model_weights_not_hardcoded_label(self):
        payloads = asset_payloads(); model_desc, tokenizer_desc = descriptors()
        model = json.loads(payloads[model_desc.artifact_id])
        # Swap the learned output neurons while leaving the label order unchanged.
        model["weights"]["w2"] = list(reversed(model["weights"]["w2"]))
        model["weights"]["b2"] = list(reversed(model["weights"]["b2"]))
        mutated = json.dumps(model, sort_keys=True, separators=(",", ":")).encode()
        mutated_desc = ArtifactDescriptor.from_bytes(
            model_desc.artifact_id, mutated, role="model", media_type=model_desc.media_type
        )
        loaders = build_default_artifact_loader_registry()
        output = loaders.execute(
            "vdnc.mlp-text-classifier/v1",
            (
                ArtifactSnapshot(mutated_desc, mutated),
                ArtifactSnapshot(tokenizer_desc, payloads[tokenizer_desc.artifact_id]),
            ),
            SimpleNamespace(input={"text": "excellent helpful feedback"}), {}, []
        )
        self.assertEqual(output, "negative")

    def test_declared_remote_implementation_does_not_preinstall_model_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            registry, implementation, *_ = build_registry(root)
            for descriptor in implementation.artifacts:
                with self.assertRaises(Exception):
                    registry.artifacts.snapshot(descriptor)

    def test_cold_start_auto_acquires_two_artifacts_then_runs_neural_inference(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root, LocalHTTPFixture(behavior_for(payloads)) as server:
            registry, implementation, sources, base, _, loader = build_registry(root, source_urls=urls(server))
            text, expected = frozen_eval()[0]
            report = NeuralCapabilityVM(registry).run(task(implementation, text, expected))
            self.assertEqual(report.final_output, expected)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(base.acquisition_calls, 2)
            self.assertEqual(base.commits, 2)
            self.assertEqual(loader.inference_calls, 1)
            self.assertEqual(sources.open_calls, 2)

    def test_warm_requests_reuse_cache_without_additional_http(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root, LocalHTTPFixture(behavior_for(payloads)) as server:
            registry, implementation, sources, _, _, loader = build_registry(root, source_urls=urls(server))
            vm = NeuralCapabilityVM(registry)
            for text, expected in frozen_eval()[:2]:
                self.assertEqual(vm.run(task(implementation, text, expected)).final_output, expected)
            self.assertEqual(sources.open_calls, 2)
            self.assertEqual(loader.inference_calls, 2)

    def test_offline_registry_restart_uses_persistent_cache(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(behavior_for(payloads)) as server:
                first, implementation, _, _, _, _ = build_registry(root, source_urls=urls(server))
                text, expected = frozen_eval()[0]
                self.assertEqual(NeuralCapabilityVM(first).run(task(implementation, text, expected)).final_output, expected)
            second, implementation2, sources2, _, _, loader2 = build_registry(root)
            text, expected = frozen_eval()[1]
            self.assertEqual(NeuralCapabilityVM(second).run(task(implementation2, text, expected)).final_output, expected)
            self.assertEqual(sources2.open_calls, 0)
            self.assertEqual(loader2.inference_calls, 1)

    def test_tampered_cached_model_is_repaired_from_bound_source_before_inference(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(behavior_for(payloads)) as server:
                first, implementation, _, _, _, _ = build_registry(root, source_urls=urls(server))
                text, expected = frozen_eval()[0]
                NeuralCapabilityVM(first).run(task(implementation, text, expected))
            model_desc = next(item for item in implementation.artifacts if item.role == "model")
            first.artifacts.committed_path_for(model_desc).write_bytes(b"tampered-neural-model")
            with LocalHTTPFixture(behavior_for(payloads)) as repair_server:
                repaired, implementation2, sources2, base2, _, loader2 = build_registry(root, source_urls=urls(repair_server))
                text, expected = frozen_eval()[2]
                report = NeuralCapabilityVM(repaired).run(task(implementation2, text, expected))
                self.assertEqual(report.final_output, expected)
                self.assertEqual(sources2.open_calls, 1)
                self.assertEqual(base2.commits, 1)
                self.assertEqual(loader2.inference_calls, 1)

    def test_tampered_cached_model_without_source_fails_before_neural_inference(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(behavior_for(payloads)) as server:
                first, implementation, _, _, _, _ = build_registry(root, source_urls=urls(server))
                text, expected = frozen_eval()[0]
                NeuralCapabilityVM(first).run(task(implementation, text, expected))
            model_desc = next(item for item in implementation.artifacts if item.role == "model")
            first.artifacts.committed_path_for(model_desc).write_bytes(b"tampered-neural-model")
            offline, implementation2, _, _, _, loader2 = build_registry(root)
            text, expected = frozen_eval()[0]
            with self.assertRaises(ExecutionFailed) as captured:
                NeuralCapabilityVM(offline).run(task(implementation2, text, expected))
            self.assertEqual(captured.exception.status, "artifact_integrity_failed")
            self.assertEqual(loader2.inference_calls, 0)

    def test_revoked_publisher_blocks_cached_neural_model_before_inference(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(behavior_for(payloads)) as server:
                first, implementation, _, _, _, _ = build_registry(root, source_urls=urls(server))
                text, expected = frozen_eval()[0]
                NeuralCapabilityVM(first).run(task(implementation, text, expected))
            offline, implementation2, _, _, _, loader2 = build_registry(root)
            offline.publisher_trust.revoke_key(PUBLISHER_ID, KEY_ID)
            text, expected = frozen_eval()[0]
            with self.assertRaises(ExecutionFailed) as captured:
                NeuralCapabilityVM(offline).run(task(implementation2, text, expected))
            self.assertEqual(captured.exception.status, "publisher_key_revoked")
            self.assertEqual(loader2.inference_calls, 0)

    def test_verifier_can_reject_real_neural_output_after_inference(self):
        payloads = asset_payloads()
        with tempfile.TemporaryDirectory() as root, LocalHTTPFixture(behavior_for(payloads)) as server:
            registry, implementation, _, _, _, loader = build_registry(root, source_urls=urls(server))
            with self.assertRaises(ExecutionFailed) as captured:
                NeuralCapabilityVM(registry).run(task(implementation, "excellent helpful feedback", "negative"))
            self.assertEqual(captured.exception.status, "verification_failed")
            self.assertEqual(loader.inference_calls, 1)


if __name__ == "__main__":
    unittest.main()
