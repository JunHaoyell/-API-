from __future__ import annotations

import argparse
import json
import secrets
import tempfile
from pathlib import Path
from typing import Any, Mapping

from experiments.http_range_fixture import LocalHTTPFixture
from experiments.neural_execution_fixture import ASSET_ROOT, asset_payloads, build_registry
from experiments.real_neural_execution import _behavior
from experiments.sentiment_chrome_probe import run_live as run_live_chrome
from experiments.unified_sentiment_live_probe import _contract, _host, _managed_authorization, _native_candidate
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionError, CapabilityDataflowProgram, CapabilityDataflowVM


METAMORPHIC_CASES = (
    ("the feedback was excellent and useful", "excellent and useful feedback", "equals_ref"),
    ("the feedback was terrible and confusing", "terrible and confusing feedback", "equals_ref"),
    ("the tutor was kind and helpful", "the rude tutor gave bad unhelpful feedback", "not_equals_ref"),
    ("this lesson was wonderful and clear", "this lesson was awful and confusing", "not_equals_ref"),
)


def metamorphic_program(source_text: str, transformed_text: str, relation: str) -> CapabilityDataflowProgram:
    if relation not in {"equals_ref", "not_equals_ref"}:
        raise ValueError("unsupported metamorphic relation")
    contract = _contract()
    invoke = lambda text, dst: {
        "op": "cap.invoke.consensus",
        "args": {
            "lease": "%lease", "dst": dst,
            "request": {"payload": {"text": text}},
            "min_witnesses": 2, "min_route_classes": 2,
        },
    }
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.6",
        "slots": [{
            "name": "classifier", "capability_id": contract.capability_id,
            "contract_digest": contract.digest, "semantic_profile_id": contract.semantic_profile_id,
        }],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "classifier", "dst": "%lease"}},
            invoke(source_text, "%source_raw"),
            {"op": "cap.verify", "args": {
                "src": "%source_raw", "dst": "%source_verified",
                "rules": [{"type": "one_of", "value": ["positive", "negative"]}],
            }},
            invoke(transformed_text, "%transformed_raw"),
            {"op": "cap.verify", "args": {
                "src": "%transformed_raw", "dst": "%transformed_verified",
                "rules": [
                    {"type": "one_of", "value": ["positive", "negative"]},
                    {"type": relation, "expected": {"$ref": "%source_verified"}},
                ],
            }},
            {"op": "ret", "args": {"src": "%transformed_verified"}},
        ],
    })


def _exactly_novel() -> bool:
    data = json.loads((ASSET_ROOT / "training-data.json").read_text("utf-8"))
    prior = {row["text"] for row in data["rows"] + data["frozen_eval"]}
    texts = [text for source, transformed, _relation in METAMORPHIC_CASES for text in (source, transformed)]
    return len(texts) == len(set(texts)) and all(text not in prior for text in texts)


def run_integration(page, prepare, readiness, cache_root: Path, source_urls: dict[str, str], server) -> dict:
    registry, _implementation, _sources, base, _coordinated, loader = build_registry(
        cache_root, source_urls=source_urls
    )
    contract = _contract()
    authorization = _managed_authorization(registry)
    nonce = secrets.token_hex(16)
    candidate = _native_candidate(prepare, readiness, nonce)

    def native_handler(request: Mapping[str, Any]) -> str:
        payload = request.get("payload")
        if not isinstance(payload, Mapping) or not isinstance(payload.get("text"), str):
            raise ValueError("sentiment request requires text")
        return str(page.evaluate("async text => await window.exp058Classify(text)", payload["text"]))

    host = _host(
        registry, contract, authorization,
        native_candidate=candidate, native_handler=native_handler, nonce=nonce,
    )
    pair_rows = []
    flat_rows = []
    for source, transformed, relation in METAMORPHIC_CASES:
        program = metamorphic_program(source, transformed, relation)
        result = CapabilityDataflowVM(host, lease_resolver=host).run(program)
        first, second = host.consensus_audit[-2:]
        passed = bool(
            result.executed_invocations == 4
            and first["witness_count"] == second["witness_count"] == 2
            and first["route_class_count"] == second["route_class_count"] == 2
        )
        pair_rows.append({
            "source": source, "transformed": transformed, "relation": relation,
            "result": result.output, "executed_invocations": result.executed_invocations,
            "program_digest": program.digest,
            "execution_graph_digest": result.execution_graph_digest,
            "verification_chain_digest": result.verification_chain_digest,
            "consensus_witness_counts": [first["witness_count"], second["witness_count"]],
            "consensus_route_class_counts": [first["route_class_count"], second["route_class_count"]],
            "passed": passed,
        })
        flat_rows.extend(({"text": source, "passed": passed}, {"text": transformed, "passed": passed}))

    # Both real routes agree on each input, but the declared relation is deliberately
    # wrong. The second RAW value must not become VERIFIED.
    violation_host = _host(
        registry, contract, authorization,
        native_candidate=candidate, native_handler=native_handler, nonce=nonce,
    )
    relation_violation_rejected = False
    committed_register_count = -1
    violation_invocations = 0
    source, transformed, _ = METAMORPHIC_CASES[0]
    try:
        CapabilityDataflowVM(violation_host, lease_resolver=violation_host).run(
            metamorphic_program(source, transformed, "not_equals_ref")
        )
    except CapabilityDataflowExecutionError as exc:
        relation_violation_rejected = "not_equals_ref:mismatch" in str(exc)
        committed_register_count = len(exc.verified_register_digests)
        violation_invocations = exc.executed_invocations

    return {
        "passed": bool(
            _exactly_novel() and len(pair_rows) == 4 and all(row["passed"] for row in pair_rows)
            and relation_violation_rejected and committed_register_count == 1
            and violation_invocations == 4 and base.acquisition_calls == 2
            and base.commits == 2 and len(server.requests) == 2 and loader.inference_calls == 10
        ),
        "native_eval_rows": flat_rows,
        "metamorphic_rows": pair_rows,
        "metamorphic_passed": sum(row["passed"] for row in pair_rows),
        "metamorphic_total": len(pair_rows),
        "all_input_strings_absent_from_training_and_prior_eval": _exactly_novel(),
        "case_specific_expected_labels_in_bytecode": False,
        "relation_violation_control": {
            "rejected": relation_violation_rejected,
            "executed_invocations": violation_invocations,
            "committed_verified_register_count": committed_register_count,
            "transformed_value_committed": False,
        },
        "artifact_acquisitions": base.acquisition_calls,
        "artifact_commits": base.commits,
        "local_model_http_requests": len(server.requests),
        "managed_neural_inferences": loader.inference_calls,
        "contract_digest": contract.digest,
        "external_ai_api_calls": 0,
    }


def run_live(*, allow_platform_download: bool = False, headless: bool = False) -> dict:
    payloads = asset_payloads()
    with tempfile.TemporaryDirectory(prefix="vdnc-exp060-") as td:
        with LocalHTTPFixture(_behavior(payloads)) as server:
            urls = {
                "artifact:exp035:model": server.url("/model"),
                "artifact:exp035:tokenizer": server.url("/tokenizer"),
            }
            def on_ready(page, prepare, readiness):
                return run_integration(page, prepare, readiness, Path(td), urls, server)
            report = run_live_chrome(
                allow_platform_download=allow_platform_download, headless=headless, on_ready=on_ready
            )
    integration = report.get("integration") or {}
    report["passed"] = bool(report.get("passed") and integration.get("passed"))
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--allow-platform-download", action="store_true")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    result = run_live(allow_platform_download=args.allow_platform_download, headless=args.headless)
    output = Path(args.output); output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"experiment": 60, "result": result}, indent=2, ensure_ascii=False) + "\n")
    integration = result.get("integration") or {}
    print(json.dumps({
        "experiment": 60, "passed": result.get("passed"), "status": result.get("status"),
        "metamorphic": f"{integration.get('metamorphic_passed', 0)}/{integration.get('metamorphic_total', 0)}",
        "relation_violation_rejected": (integration.get("relation_violation_control") or {}).get("rejected"),
        "reason": result.get("reason"),
    }, ensure_ascii=False))
    if not result.get("passed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
