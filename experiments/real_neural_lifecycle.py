from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from experiments.neural_execution_fixture import (
    KEY_ID,
    PUBLISHER_ID,
    asset_payloads,
    build_registry,
    frozen_eval,
    task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM


def _behavior(payloads):
    def behavior(index, path, headers):
        del index, headers
        if path == "/model":
            return ResponseSpec(200, payloads["artifact:exp035:model"], {"ETag": '"model-v1"'})
        if path == "/tokenizer":
            return ResponseSpec(200, payloads["artifact:exp035:tokenizer"], {"ETag": '"tokenizer-v1"'})
        return ResponseSpec(404, b"")
    return behavior


def _urls(server):
    return {
        "artifact:exp035:model": server.url("/model"),
        "artifact:exp035:tokenizer": server.url("/tokenizer"),
    }


def run(output: str | None = None) -> dict[str, object]:
    payloads = asset_payloads()
    cases = frozen_eval()
    observations: list[dict[str, object]] = []

    # One root exercises cold -> warm -> process-style offline restart.
    with tempfile.TemporaryDirectory(prefix="vdnc-exp035-life-") as root:
        with LocalHTTPFixture(_behavior(payloads)) as server:
            reg, impl, sources, base, _, loader = build_registry(root, source_urls=_urls(server))
            text, expected = cases[0]
            report = NeuralCapabilityVM(reg).run(task(impl, text, expected))
            observations.append({
                "id": "cold_start_auto_acquire",
                "passed": report.final_output == expected and sources.open_calls == 2 and base.commits == 2 and loader.inference_calls == 1,
                "http_requests": sources.open_calls,
                "commits": base.commits,
                "neural_inference_calls": loader.inference_calls,
            })
            before = sources.open_calls
            text, expected = cases[1]
            report = NeuralCapabilityVM(reg).run(task(impl, text, expected))
            observations.append({
                "id": "warm_cache_no_network",
                "passed": report.final_output == expected and sources.open_calls == before and loader.inference_calls == 2,
                "http_delta": sources.open_calls - before,
            })

        offline, impl2, offline_sources, _, _, offline_loader = build_registry(root)
        text, expected = cases[2]
        report = NeuralCapabilityVM(offline).run(task(impl2, text, expected))
        observations.append({
            "id": "offline_restart_persistent_cache",
            "passed": report.final_output == expected and offline_sources.open_calls == 0 and offline_loader.inference_calls == 1,
            "http_requests": offline_sources.open_calls,
            "neural_inference_calls": offline_loader.inference_calls,
        })

        model_desc = next(item for item in impl2.artifacts if item.role == "model")
        offline.artifacts.committed_path_for(model_desc).write_bytes(b"tampered-model")
        no_source, impl3, no_sources, _, _, no_loader = build_registry(root)
        text, expected = cases[0]
        status = None
        try:
            NeuralCapabilityVM(no_source).run(task(impl3, text, expected))
        except ExecutionFailed as exc:
            status = exc.status
        observations.append({
            "id": "tampered_cache_offline_fail_closed",
            "passed": status == "artifact_integrity_failed" and no_loader.inference_calls == 0 and no_sources.open_calls == 0,
            "status": status,
            "neural_inference_calls": no_loader.inference_calls,
        })

        with LocalHTTPFixture(_behavior(payloads)) as repair_server:
            repaired, impl4, repair_sources, repair_base, _, repair_loader = build_registry(
                root, source_urls=_urls(repair_server)
            )
            text, expected = cases[3]
            report = NeuralCapabilityVM(repaired).run(task(impl4, text, expected))
            observations.append({
                "id": "tampered_cache_auto_repair",
                "passed": report.final_output == expected and repair_sources.open_calls == 1 and repair_base.commits == 1 and repair_loader.inference_calls == 1,
                "http_requests": repair_sources.open_calls,
                "commits": repair_base.commits,
                "neural_inference_calls": repair_loader.inference_calls,
            })

        revoked, impl5, revoked_sources, _, _, revoked_loader = build_registry(root)
        revoked.publisher_trust.revoke_key(PUBLISHER_ID, KEY_ID)
        text, expected = cases[4]
        status = None
        try:
            NeuralCapabilityVM(revoked).run(task(impl5, text, expected))
        except ExecutionFailed as exc:
            status = exc.status
        observations.append({
            "id": "revoked_publisher_blocks_cached_model",
            "passed": status == "publisher_key_revoked" and revoked_loader.inference_calls == 0 and revoked_sources.open_calls == 0,
            "status": status,
            "neural_inference_calls": revoked_loader.inference_calls,
        })

    result = {
        "experiment": 35,
        "mode": "real_neural_lifecycle",
        "total": len(observations),
        "passed": sum(bool(item["passed"]) for item in observations),
        "api_calls": 0,
        "scenarios": observations,
    }
    if output:
        Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output")
    args = parser.parse_args()
    result = run(args.output)
    print(json.dumps({k: v for k, v in result.items() if k != "scenarios"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
