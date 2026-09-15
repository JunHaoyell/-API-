from __future__ import annotations

import argparse
import importlib.util
import json
import os
import tempfile
from pathlib import Path
from time import perf_counter

from experiments.public_text_transformer_fixture import (
    PUBLIC_MODEL_BYTES,
    PUBLIC_MODEL_SHA256,
    PUBLIC_MODEL_URL,
    PUBLIC_VOCAB_BYTES,
    PUBLIC_VOCAB_SHA256,
    PUBLIC_VOCAB_URL,
    build_registry,
    task,
)
from vdnc_vm.runtime import NeuralCapabilityVM


def _require_runtime_dependencies() -> None:
    missing = [
        name
        for name in ("torch", "safetensors", "cryptography", "certifi")
        if importlib.util.find_spec(name) is None
    ]
    if missing:
        raise RuntimeError(
            "Experiment 037 requires: "
            + ", ".join(missing)
            + ". Install with the same Python interpreter, e.g. "
            "python3 -m pip install torch safetensors cryptography certifi"
        )


def run(output: str | None = None) -> dict[str, object]:
    _require_runtime_dependencies()
    probes = [
        "Hello, world! How are you today?",
        "This movie is good.",
        "A tiny transformer model.",
        "The quick brown fox jumps over the lazy dog.",
    ]
    model_url = os.environ.get("VDNC_EXP037_MODEL_URL", PUBLIC_MODEL_URL)
    vocab_url = os.environ.get("VDNC_EXP037_VOCAB_URL", PUBLIC_VOCAB_URL)

    with tempfile.TemporaryDirectory(prefix="vdnc-exp037-") as root:
        registry, implementation, sources, base, _, loader = build_registry(
            root,
            model_source_url=model_url,
            vocab_source_url=vocab_url,
        )
        vm = NeuralCapabilityVM(registry)
        started = perf_counter()
        outputs: list[str] = []
        known_token_ids: list[int] | None = None
        known_tokens: list[str] | None = None
        for index, text in enumerate(probes):
            outputs.append(vm.run(task(implementation, text)).final_output)
            if index == 0:
                known_token_ids = list(loader.last_token_ids)
                known_tokens = list(loader.last_tokens)
        cold_seconds = perf_counter() - started
        cold_http = sources.open_calls
        cold_acquisitions = base.acquisition_calls
        cold_commits = base.commits
        publications = registry.bundle_publications.publication_calls

        warm_before = sources.open_calls
        repeat = vm.run(task(implementation, probes[1])).final_output
        warm_http_delta = sources.open_calls - warm_before

        offline, impl2, offline_sources, _, _, offline_loader = build_registry(root)
        offline_repeat = NeuralCapabilityVM(offline).run(task(impl2, probes[1])).final_output

        result = {
            "experiment": 37,
            "mode": "public_pretrained_transformer_natural_language",
            "model": "gtvfrog/BERT-Tiny",
            "tokenizer": "BERT uncased WordPiece vocab",
            "model_source_url": model_url,
            "vocab_source_url": vocab_url,
            "model_sha256": PUBLIC_MODEL_SHA256,
            "model_bytes": PUBLIC_MODEL_BYTES,
            "vocab_sha256": PUBLIC_VOCAB_SHA256,
            "vocab_bytes": PUBLIC_VOCAB_BYTES,
            "probe_cases": len(probes),
            "distinct_probe_outputs": len(set(outputs)),
            "tokenizer_calls": loader.tokenizer_calls,
            "transformer_inference_calls": loader.inference_calls,
            "known_probe_token_ids": known_token_ids,
            "known_probe_tokens": known_tokens,
            "cold_http_requests": cold_http,
            "artifact_acquisitions": cold_acquisitions,
            "artifact_commits": cold_commits,
            "bundle_publications": publications,
            "warm_http_delta": warm_http_delta,
            "warm_same_output": repeat == outputs[1],
            "offline_http_requests": offline_sources.open_calls,
            "offline_same_output": offline_repeat == outputs[1],
            "offline_tokenizer_calls": offline_loader.tokenizer_calls,
            "offline_transformer_inference_calls": offline_loader.inference_calls,
            "api_calls": 0,
            "cold_wall_seconds": round(cold_seconds, 6),
            "outputs": outputs,
        }

    if output:
        Path(output).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output")
    args = parser.parse_args()
    result = run(args.output)
    hidden = {"outputs", "known_probe_tokens"}
    print(json.dumps({k: v for k, v in result.items() if k not in hidden}, ensure_ascii=False))


if __name__ == "__main__":
    main()
