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
from experiments.unified_sentiment_live_probe import (
    _contract,
    _host,
    _managed_authorization,
    _native_candidate,
)
from vdnc_vm.capability_dataflow import (
    CapabilityDataflowExecutionError,
    CapabilityDataflowProgram,
    CapabilityDataflowVM,
)


NOVEL_EVAL = (
    ("the feedback was excellent and useful", "positive"),
    ("a kind tutor gave clear helpful practice", "positive"),
    ("i enjoyed this wonderful lesson", "positive"),
    ("great supportive teaching", "positive"),
    ("the feedback was terrible and confusing", "negative"),
    ("a rude tutor gave bad useless practice", "negative"),
    ("i hated this awful lesson", "negative"),
    ("horrible unhelpful teaching", "negative"),
)


def consensus_program(text: str) -> CapabilityDataflowProgram:
    contract = _contract()
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.6",
        "slots": [{
            "name": "classifier",
            "capability_id": contract.capability_id,
            "contract_digest": contract.digest,
            "semantic_profile_id": contract.semantic_profile_id,
        }],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "classifier", "dst": "%lease"}},
            {"op": "cap.invoke.consensus", "args": {
                "lease": "%lease",
                "dst": "%raw",
                "request": {"payload": {"text": text}},
                "min_witnesses": 2,
                "min_route_classes": 2,
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw",
                "dst": "%verified",
                "rules": [{"type": "one_of", "value": ["positive", "negative"]}],
            }},
            {"op": "ret", "args": {"src": "%verified"}},
        ],
    })


def _is_exactly_novel() -> bool:
    data = json.loads((ASSET_ROOT / "training-data.json").read_text("utf-8"))
    prior = {row["text"] for row in data["rows"] + data["frozen_eval"]}
    return all(text not in prior for text, _expected in NOVEL_EVAL)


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
        registry,
        contract,
        authorization,
        native_candidate=candidate,
        native_handler=native_handler,
        nonce=nonce,
    )
    rows = []
    programs_case_answer_free = True
    for text, benchmark_expected in NOVEL_EVAL:
        program = consensus_program(text)
        rules = program.instructions[2].args["rules"]
        programs_case_answer_free = programs_case_answer_free and rules == [
            {"type": "one_of", "value": ["positive", "negative"]}
        ]
        result = CapabilityDataflowVM(host, lease_resolver=host).run(program)
        audit = host.consensus_audit[-1]
        rows.append({
            "text": text,
            "benchmark_expected": benchmark_expected,
            "label": result.output,
            "program_digest": program.digest,
            "execution_graph_digest": result.execution_graph_digest,
            "verification_chain_digest": result.verification_chain_digest,
            "executed_invocations": result.executed_invocations,
            "witness_count": audit["witness_count"],
            "route_class_count": audit["route_class_count"],
            "agreement_digest": audit["agreement_digest"],
            "passed": bool(
                result.output == benchmark_expected
                and result.executed_invocations == 2
                and audit["witness_count"] == 2
                and audit["route_class_count"] == 2
            ),
        })

    # Live fault injection: both real routes execute, then the native adapter corrupts
    # its observed label. The VM must expose no verified value.
    def corrupted_native_handler(request: Mapping[str, Any]) -> str:
        observed = native_handler(request)
        return "negative" if observed == "positive" else "positive"

    disagreement_host = _host(
        registry,
        contract,
        authorization,
        native_candidate=candidate,
        native_handler=corrupted_native_handler,
        nonce=nonce,
    )
    disagreement_rejected = False
    disagreement_verified_registers: dict[str, str] | None = None
    disagreement_invocations = 0
    try:
        CapabilityDataflowVM(disagreement_host, lease_resolver=disagreement_host).run(
            consensus_program(NOVEL_EVAL[0][0])
        )
    except CapabilityDataflowExecutionError as exc:
        disagreement_rejected = "unified_consensus_disagreement" in str(exc)
        disagreement_verified_registers = exc.verified_register_digests
        disagreement_invocations = exc.executed_invocations

    managed_only_host = _host(registry, contract, authorization, nonce=nonce)
    single_route_rejected = False
    single_route_invocations = 0
    try:
        CapabilityDataflowVM(managed_only_host, lease_resolver=managed_only_host).run(
            consensus_program(NOVEL_EVAL[1][0])
        )
    except CapabilityDataflowExecutionError as exc:
        single_route_rejected = "unified_consensus_insufficient" in str(exc)
        single_route_invocations = exc.executed_invocations

    exactly_novel = _is_exactly_novel()
    return {
        "passed": bool(
            exactly_novel
            and programs_case_answer_free
            and len(rows) == 8
            and all(row["passed"] for row in rows)
            and disagreement_rejected
            and disagreement_verified_registers == {}
            and disagreement_invocations == 2
            and single_route_rejected
            and single_route_invocations == 1
            and base.acquisition_calls == 2
            and base.commits == 2
            and len(server.requests) == 2
            and loader.inference_calls == 10
        ),
        "native_eval_rows": rows,
        "novel_inputs_absent_from_training_and_frozen_eval": exactly_novel,
        "programs_contain_no_case_specific_expected_label": programs_case_answer_free,
        "consensus_passed": sum(row["passed"] for row in rows),
        "consensus_total": len(rows),
        "disagreement_negative_control": {
            "rejected": disagreement_rejected,
            "executed_invocations": disagreement_invocations,
            "verified_register_digests": disagreement_verified_registers,
        },
        "single_route_negative_control": {
            "rejected": single_route_rejected,
            "executed_invocations": single_route_invocations,
        },
        "artifact_acquisitions": base.acquisition_calls,
        "artifact_commits": base.commits,
        "local_model_http_requests": len(server.requests),
        "managed_neural_inferences": loader.inference_calls,
        "contract_digest": contract.digest,
        "native_attestation_digest": candidate.native_attestation.attestation_digest,
        "native_semantic_evidence_digest": candidate.semantic_evidence.evidence_digest,
        "managed_semantic_evidence_digest": authorization.evidence.digest,
        "external_ai_api_calls": 0,
    }


def run_live(*, allow_platform_download: bool = False, headless: bool = False) -> dict:
    payloads = asset_payloads()
    with tempfile.TemporaryDirectory(prefix="vdnc-exp059-") as td:
        with LocalHTTPFixture(_behavior(payloads)) as server:
            urls = {
                "artifact:exp035:model": server.url("/model"),
                "artifact:exp035:tokenizer": server.url("/tokenizer"),
            }

            def on_ready(page, prepare, readiness):
                return run_integration(page, prepare, readiness, Path(td), urls, server)

            report = run_live_chrome(
                allow_platform_download=allow_platform_download,
                headless=headless,
                on_ready=on_ready,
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
    result = run_live(
        allow_platform_download=args.allow_platform_download,
        headless=args.headless,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"experiment": 59, "result": result}, indent=2, ensure_ascii=False) + "\n")
    integration = result.get("integration") or {}
    print(json.dumps({
        "experiment": 59,
        "passed": result.get("passed"),
        "status": result.get("status"),
        "consensus": f"{integration.get('consensus_passed', 0)}/{integration.get('consensus_total', 0)}",
        "disagreement_rejected": (integration.get("disagreement_negative_control") or {}).get("rejected"),
        "single_route_rejected": (integration.get("single_route_negative_control") or {}).get("rejected"),
        "reason": result.get("reason"),
    }, ensure_ascii=False))
    if not result.get("passed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
