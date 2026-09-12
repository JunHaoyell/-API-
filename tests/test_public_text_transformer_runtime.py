from __future__ import annotations

import tempfile
import unittest

from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from experiments.public_text_transformer_fixture import build_registry, task
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactLoaderError
from vdnc_vm.runtime import NeuralCapabilityVM


COMMON_IDS = {
    0: "[PAD]",
    100: "[UNK]",
    101: "[CLS]",
    102: "[SEP]",
    103: "[MASK]",
    999: "!",
    1010: ",",
    1029: "?",
    1037: "a",
    1996: "the",
    2003: "is",
    2017: "you",
    2023: "this",
    2024: "are",
    2088: "world",
    2129: "how",
    2204: "good",
    2651: "today",
    3185: "movie",
    3231: "test",
    7592: "hello",
}


def synthetic_vocab_bytes() -> bytes:
    tokens = [f"vdnc_token_{i}" for i in range(30522)]
    for index, token in COMMON_IDS.items():
        tokens[index] = token
    return ("\n".join(tokens) + "\n").encode("utf-8")


def synthetic_bert_bytes() -> bytes:
    import torch
    from safetensors.torch import save

    torch.manual_seed(37)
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
        base = f"encoder.layer.{i}"
        for name in ("query", "key", "value"):
            state[f"{base}.attention.self.{name}.weight"] = r(128, 128)
            state[f"{base}.attention.self.{name}.bias"] = r(128)
        state[f"{base}.attention.output.dense.weight"] = r(128, 128)
        state[f"{base}.attention.output.dense.bias"] = r(128)
        state[f"{base}.attention.output.LayerNorm.weight"] = torch.ones(128)
        state[f"{base}.attention.output.LayerNorm.bias"] = torch.zeros(128)
        state[f"{base}.intermediate.dense.weight"] = r(512, 128)
        state[f"{base}.intermediate.dense.bias"] = r(512)
        state[f"{base}.output.dense.weight"] = r(128, 512)
        state[f"{base}.output.dense.bias"] = r(128)
        state[f"{base}.output.LayerNorm.weight"] = torch.ones(128)
        state[f"{base}.output.LayerNorm.bias"] = torch.zeros(128)
    return save(state)


class PublicTextTransformerRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import torch  # noqa: F401
            import safetensors  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest(f"torch+safetensors required: {exc}")
        cls.model_payload = synthetic_bert_bytes()
        cls.vocab_payload = synthetic_vocab_bytes()
        cls.model_descriptor = ArtifactDescriptor.from_bytes(
            "artifact:test:bert-text-model",
            cls.model_payload,
            role="model",
            media_type="application/x-safetensors",
        )
        cls.vocab_descriptor = ArtifactDescriptor.from_bytes(
            "artifact:test:bert-text-vocab",
            cls.vocab_payload,
            role="tokenizer",
            media_type="text/plain; charset=utf-8",
        )

    def test_wordpiece_pipeline_maps_known_sentence_to_standard_ids(self):
        with tempfile.TemporaryDirectory(prefix="vdnc-exp037-tokenizer-") as root:
            registry, implementation, _, _, _, loader = build_registry(
                root,
                model_descriptor_override=self.model_descriptor,
                vocab_descriptor_override=self.vocab_descriptor,
            )
            registry.artifacts.install(self.model_descriptor, self.model_payload)
            registry.artifacts.install(self.vocab_descriptor, self.vocab_payload)
            out = NeuralCapabilityVM(registry).run(
                task(implementation, "Hello, world! How are you today?")
            ).final_output
            self.assertRegex(out, r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(
                loader.last_token_ids,
                (101, 7592, 1010, 2088, 999, 2129, 2024, 2017, 2651, 1029, 102),
            )
            self.assertEqual(loader.tokenizer_calls, 1)
            self.assertEqual(loader.inference_calls, 1)

    def test_vnc_cold_acquires_model_and_vocab_then_offline_restart(self):
        def behavior(index, path, headers):
            del index, headers
            if path == "/model":
                return ResponseSpec(200, self.model_payload, {"ETag": '"model-v1"'})
            if path == "/vocab":
                return ResponseSpec(200, self.vocab_payload, {"ETag": '"vocab-v1"'})
            return ResponseSpec(404, b"")

        with tempfile.TemporaryDirectory(prefix="vdnc-exp037-e2e-") as root:
            with LocalHTTPFixture(behavior) as server:
                registry, implementation, sources, base, _, loader = build_registry(
                    root,
                    model_source_url=server.url("/model"),
                    vocab_source_url=server.url("/vocab"),
                    model_descriptor_override=self.model_descriptor,
                    vocab_descriptor_override=self.vocab_descriptor,
                )
                output = NeuralCapabilityVM(registry).run(
                    task(implementation, "This movie is good.")
                ).final_output
                self.assertRegex(output, r"^sha256:[0-9a-f]{64}$")
                self.assertEqual(sources.open_calls, 2)
                self.assertEqual(base.commits, 2)
                self.assertEqual(loader.tokenizer_calls, 1)
                self.assertEqual(loader.inference_calls, 1)

            offline, impl2, offline_sources, _, _, offline_loader = build_registry(
                root,
                model_descriptor_override=self.model_descriptor,
                vocab_descriptor_override=self.vocab_descriptor,
            )
            output2 = NeuralCapabilityVM(offline).run(
                task(impl2, "This movie is good.")
            ).final_output
            self.assertEqual(output2, output)
            self.assertEqual(offline_sources.open_calls, 0)
            self.assertEqual(offline_loader.tokenizer_calls, 1)
            self.assertEqual(offline_loader.inference_calls, 1)

    def test_vocab_tamper_fails_before_neural_inference(self):
        with tempfile.TemporaryDirectory(prefix="vdnc-exp037-badvocab-") as root:
            registry, implementation, _, _, _, loader = build_registry(
                root,
                model_descriptor_override=self.model_descriptor,
                vocab_descriptor_override=self.vocab_descriptor,
            )
            registry.artifacts.install(self.model_descriptor, self.model_payload)
            # Install verified bytes, then tamper committed storage underneath the descriptor.
            registry.artifacts.install(self.vocab_descriptor, self.vocab_payload)
            path = registry.artifacts._committed_path(self.vocab_descriptor)
            path.write_bytes(b"[PAD]\n[UNK]\n")
            with self.assertRaises(Exception):
                NeuralCapabilityVM(registry).run(task(implementation, "hello world"))
            self.assertEqual(loader.inference_calls, 0)
            self.assertEqual(loader.tokenizer_calls, 0)

    def test_uncased_accent_normalization_matches_vocab(self):
        with tempfile.TemporaryDirectory(prefix="vdnc-exp037-accent-") as root:
            registry, implementation, _, _, _, loader = build_registry(
                root,
                model_descriptor_override=self.model_descriptor,
                vocab_descriptor_override=self.vocab_descriptor,
            )
            registry.artifacts.install(self.model_descriptor, self.model_payload)
            registry.artifacts.install(self.vocab_descriptor, self.vocab_payload)
            NeuralCapabilityVM(registry).run(task(implementation, "HÉLLO"))
            self.assertEqual(loader.last_token_ids, (101, 7592, 102))

    def test_too_many_wordpieces_fail_before_neural_inference(self):
        with tempfile.TemporaryDirectory(prefix="vdnc-exp037-long-") as root:
            registry, implementation, _, _, _, loader = build_registry(
                root,
                model_descriptor_override=self.model_descriptor,
                vocab_descriptor_override=self.vocab_descriptor,
            )
            registry.artifacts.install(self.model_descriptor, self.model_payload)
            registry.artifacts.install(self.vocab_descriptor, self.vocab_payload)
            with self.assertRaises(Exception):
                NeuralCapabilityVM(registry).run(task(implementation, " ".join(["hello"] * 511)))
            self.assertEqual(loader.inference_calls, 0)

    def test_text_boundary_does_not_require_application_token_ids(self):
        with tempfile.TemporaryDirectory(prefix="vdnc-exp037-text-") as root:
            registry, implementation, _, _, _, loader = build_registry(
                root,
                model_descriptor_override=self.model_descriptor,
                vocab_descriptor_override=self.vocab_descriptor,
            )
            registry.artifacts.install(self.model_descriptor, self.model_payload)
            registry.artifacts.install(self.vocab_descriptor, self.vocab_payload)
            program = task(implementation, "Hello world")
            self.assertEqual(program.steps[0].input, {"text": "Hello world"})
            NeuralCapabilityVM(registry).run(program)
            self.assertGreater(len(loader.last_token_ids), 2)


if __name__ == "__main__":
    unittest.main()
