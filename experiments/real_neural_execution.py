from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from time import perf_counter

from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from experiments.neural_execution_fixture import asset_payloads, build_registry, frozen_eval, task
from vdnc_vm.runtime import NeuralCapabilityVM


def _behavior(payloads):
    def behavior(index, path, headers):
        del index, headers
        if path == "/model":
            return ResponseSpec(200, payloads["artifact:exp035:model"], {"ETag": '"model-v1"'})
        if path == "/tokenizer":
            return ResponseSpec(200, payloads["artifact:exp035:tokenizer"], {"ETag": '"tokenizer-v1"'})
        return ResponseSpec(404, b"")
    return behavior


def run(output: str | None = None) -> dict[str, object]:
    payloads = asset_payloads()
    cases = frozen_eval()
    records = []
    with tempfile.TemporaryDirectory(prefix="vdnc-exp035-") as root:
        with LocalHTTPFixture(_behavior(payloads)) as server:
            source_urls = {
                "artifact:exp035:model": server.url("/model"),
                "artifact:exp035:tokenizer": server.url("/tokenizer"),
            }
            registry, implementation, sources, base, _, loader = build_registry(
                root, source_urls=source_urls
            )
            vm = NeuralCapabilityVM(registry)
            started = perf_counter()
            for text, expected in cases:
                case_start = perf_counter()
                report = vm.run(task(implementation, text, expected))
                records.append({
                    "text": text,
                    "expected": expected,
                    "predicted": report.final_output,
                    "passed": report.final_output == expected,
                    "wall_ms": round((perf_counter() - case_start) * 1000, 3),
                })
            wall = perf_counter() - started
            floor = registry.release_freshness.floor(
                "publisher.vdnc.reference", "vdnc.reference/sentiment/tiny-mlp/stable"
            )
            result = {
                "experiment": 35,
                "mode": "real_neural_execution",
                "total": len(cases),
                "correct": sum(bool(item["passed"]) for item in records),
                "neural_inference_calls": loader.inference_calls,
                "api_calls": 0,
                "http_requests": len(server.requests),
                "artifact_acquisitions": base.acquisition_calls,
                "artifact_commits": base.commits,
                "bundle_publications": registry.bundle_publications.publication_calls,
                "release_floor": None if floor is None else floor.release_epoch,
                "model_sha256": "sha256:" + hashlib.sha256(payloads["artifact:exp035:model"]).hexdigest(),
                "tokenizer_sha256": "sha256:" + hashlib.sha256(payloads["artifact:exp035:tokenizer"]).hexdigest(),
                "model_bytes": len(payloads["artifact:exp035:model"]),
                "tokenizer_bytes": len(payloads["artifact:exp035:tokenizer"]),
                "wall_seconds": round(wall, 6),
                "cases": records,
            }
    if output:
        Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output")
    args = parser.parse_args()
    result = run(args.output)
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
