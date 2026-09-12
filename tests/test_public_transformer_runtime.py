from __future__ import annotations

import re
import tempfile
import unittest
from types import SimpleNamespace

from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from experiments.public_transformer_fixture import build_registry, task
from vdnc_vm.runtime import NeuralCapabilityVM

from vdnc_vm.artifacts import (
    ArtifactDescriptor,
    ArtifactLoaderError,
    ArtifactSnapshot,
    BertTinySafetensorsProbeLoader,
)


class PublicTransformerRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import torch
            from safetensors.torch import save
        except ImportError as exc:
            raise unittest.SkipTest(f"torch+safetensors required: {exc}")
        torch.manual_seed(7)
        def r(*shape):
            return torch.randn(*shape, dtype=torch.float32) * 0.02
        state = {
            "embeddings.word_embeddings.weight": r(30522, 128),
            "embeddings.position_embeddings.weight": r(512, 128),
            "embeddings.token_type_embeddings.weight": r(2, 128),
            "embeddings.LayerNorm.weight": torch.ones(128),
            "embeddings.LayerNorm.bias": torch.zeros(128),
        }
        for i in range(2):
            b = f"encoder.layer.{i}"
            for name in ("query", "key", "value"):
                state[f"{b}.attention.self.{name}.weight"] = r(128, 128)
                state[f"{b}.attention.self.{name}.bias"] = r(128)
            state[f"{b}.attention.output.dense.weight"] = r(128, 128)
            state[f"{b}.attention.output.dense.bias"] = r(128)
            state[f"{b}.attention.output.LayerNorm.weight"] = torch.ones(128)
            state[f"{b}.attention.output.LayerNorm.bias"] = torch.zeros(128)
            state[f"{b}.intermediate.dense.weight"] = r(512, 128)
            state[f"{b}.intermediate.dense.bias"] = r(512)
            state[f"{b}.output.dense.weight"] = r(128, 512)
            state[f"{b}.output.dense.bias"] = r(128)
            state[f"{b}.output.LayerNorm.weight"] = torch.ones(128)
            state[f"{b}.output.LayerNorm.bias"] = torch.zeros(128)
        cls.payload = save(state)
        cls.descriptor = ArtifactDescriptor.from_bytes(
            "artifact:test:bert-tiny",
            cls.payload,
            role="model",
            media_type="application/x-safetensors",
        )
        cls.snapshot = ArtifactSnapshot(cls.descriptor, cls.payload)

    def test_real_transformer_forward_returns_sha256(self):
        loader = BertTinySafetensorsProbeLoader()
        a = loader((self.snapshot,), SimpleNamespace(input={"token_ids": [101, 103, 102]}), {}, [])
        b = loader((self.snapshot,), SimpleNamespace(input={"token_ids": [101, 1996, 102]}), {}, [])
        self.assertRegex(a, r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(b, r"^sha256:[0-9a-f]{64}$")
        self.assertNotEqual(a, b)
        self.assertEqual(loader.inference_calls, 2)
        self.assertGreater(loader.last_cls_norm, 0.0)

    def test_vnc_end_to_end_acquire_cache_and_offline_restart(self):
        descriptor = self.descriptor
        payload = self.payload

        def behavior(index, path, headers):
            del index, headers
            if path == "/model":
                return ResponseSpec(200, payload, {"ETag": '"synthetic-bert-v1"'})
            return ResponseSpec(404, b"")

        with tempfile.TemporaryDirectory(prefix="vdnc-exp036-test-") as root:
            with LocalHTTPFixture(behavior) as server:
                registry, implementation, sources, base, _, loader = build_registry(
                    root, source_url=server.url("/model"), descriptor_override=descriptor
                )
                output = NeuralCapabilityVM(registry).run(
                    task(implementation, [101, 103, 102])
                ).final_output
                self.assertRegex(output, r"^sha256:[0-9a-f]{64}$")
                self.assertEqual(sources.open_calls, 1)
                self.assertEqual(base.commits, 1)
                self.assertEqual(loader.inference_calls, 1)

            offline, impl2, offline_sources, _, _, offline_loader = build_registry(
                root, descriptor_override=descriptor
            )
            output2 = NeuralCapabilityVM(offline).run(task(impl2, [101, 103, 102])).final_output
            self.assertEqual(output2, output)
            self.assertEqual(offline_sources.open_calls, 0)
            self.assertEqual(offline_loader.inference_calls, 1)

    def test_invalid_token_ids_fail_closed_before_inference(self):
        loader = BertTinySafetensorsProbeLoader()
        with self.assertRaises(ArtifactLoaderError):
            loader((self.snapshot,), SimpleNamespace(input={"token_ids": [30522]}), {}, [])
        self.assertEqual(loader.inference_calls, 0)

    def test_wrong_artifact_role_is_rejected(self):
        loader = BertTinySafetensorsProbeLoader()
        bad_desc = ArtifactDescriptor.from_bytes(
            "artifact:test:not-model", self.payload, role="adapter", media_type="application/x-safetensors"
        )
        with self.assertRaises(ArtifactLoaderError):
            loader((ArtifactSnapshot(bad_desc, self.payload),), SimpleNamespace(input={"token_ids": [101]}), {}, [])
        self.assertEqual(loader.inference_calls, 0)


if __name__ == "__main__":
    unittest.main()
