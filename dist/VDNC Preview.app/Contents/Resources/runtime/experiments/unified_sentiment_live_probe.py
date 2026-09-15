from __future__ import annotations

import argparse
import json
import secrets
import tempfile
from pathlib import Path
from typing import Any, Mapping

from experiments.http_range_fixture import LocalHTTPFixture
from experiments.native_capability_fixture import CHROME_ADAPTER
from experiments.neural_execution_fixture import (
    CAPABILITY_ID, IMPLEMENTATION_ID, asset_payloads, build_registry,
    frozen_eval, reference_signer,
)
from experiments.real_neural_execution import _behavior
from experiments.sentiment_chrome_probe import run_live as run_live_chrome
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowVM
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.native_capability import (
    NativeCapabilityAttestation, NativeCapabilityContract, NativeCapabilityObservation,
    NativeCapabilityTrustStore, NativeCapabilityVerifier, NativeChallengeEvidence,
)
from vdnc_vm.portable_capability import (
    CrossPlatformCapabilityVerifier, PlatformCapabilityCandidate, PortableCapabilityRequest,
    PortableSemanticEvidence,
)
from vdnc_vm.unified_capability import (
    ManagedSemanticAuthorization, ManagedSemanticEvidence, UnifiedCapabilityContract,
    UnifiedCapabilityHost, UnifiedCapabilitySpec,
)


SEMANTIC_PROFILE = "vdnc.sentiment.binary.v1"


def _contract() -> UnifiedCapabilityContract:
    native = PortableCapabilityRequest(
        NativeCapabilityContract(
            capability_id=CAPABILITY_ID,
            input_modalities=("text",),
            output_modalities=("text",),
            languages=("en",),
            min_context_tokens=1024,
            required_features=("guided_generation",),
            locality="local_only",
            require_offline_challenge=True,
        ),
        SEMANTIC_PROFILE,
    )
    return UnifiedCapabilityContract(native, BUILTIN_MANIFESTS[CAPABILITY_ID])


def _program(contract: UnifiedCapabilityContract, text: str, expected: str) -> CapabilityDataflowProgram:
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.2",
        "slots": [{
            "name": "classifier",
            "capability_id": contract.capability_id,
            "contract_digest": contract.digest,
            "semantic_profile_id": contract.semantic_profile_id,
        }],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "classifier", "dst": "%lease"}},
            {"op": "cap.invoke", "args": {
                "lease": "%lease", "dst": "%raw",
                "request": {"payload": {"text": text}},
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw", "dst": "%verified",
                "rules": [{"type": "equals", "value": expected}],
            }},
            {"op": "ret", "args": {"src": "%verified"}},
        ],
    })


def _managed_authorization(registry) -> ManagedSemanticAuthorization:
    implementation = registry.implementation_manifests[IMPLEMENTATION_ID]
    evidence = ManagedSemanticEvidence(
        semantic_profile_id=SEMANTIC_PROFILE,
        capability_manifest_sha256=registry.manifests[IMPLEMENTATION_ID].digest,
        implementation_manifest_sha256=implementation.digest,
        executed=True,
        passed=True,
        checks={"frozen_reference_eval_8_of_8": True, "binary_label_schema": True},
    )
    signer = reference_signer()
    return ManagedSemanticAuthorization(
        evidence,
        signer.sign("managed_semantic_evidence", evidence.digest),
    )


def _native_candidate(prepare: Mapping[str, Any], readiness: Mapping[str, Any], nonce: str) -> PlatformCapabilityCandidate:
    controls = readiness.get("results")
    expected_controls = (
        ("i love this excellent lesson", "positive"),
        ("i hated this awful lesson", "negative"),
    )
    passed = bool(
        readiness.get("passed")
        and isinstance(controls, list)
        and len(controls) == len(expected_controls)
        and all(
            isinstance(row, Mapping)
            and row.get("text") == expected_text
            and row.get("expected") == expected_label
            and row.get("label") == expected_label
            and row.get("passed") is True
            for row, (expected_text, expected_label) in zip(controls, expected_controls)
        )
    )
    observation = NativeCapabilityObservation(
        provider_id="chrome.language-model",
        adapter_id=CHROME_ADAPTER,
        api_surface="globalThis.LanguageModel",
        capability_ids=(CAPABILITY_ID,),
        availability=str(prepare.get("availabilityAfterCreate") or "unavailable"),
        locality="platform_managed_local",
        input_modalities=("text",),
        output_modalities=("text",),
        languages=("en",),
        context_tokens=int(prepare.get("contextWindow") or 0),
        features=("guided_generation",),
        platform_managed_download=True,
        probe_nonce=nonce,
        live_probe=True,
        metadata={"source": "target_chrome_offline_probe", "model_identity_exposed_to_application": False},
    )
    challenge = NativeChallengeEvidence(
        provider_id=observation.provider_id,
        probe_nonce=nonce,
        executed=True,
        passed=passed,
        offline=True,
        remote_inference_requests=0,
        checks={"positive_control": passed, "negative_control": passed},
        detail={"challenge_count": len(readiness.get("results", []))},
    )
    attestation = NativeCapabilityAttestation.create(observation, challenge)
    semantic = PortableSemanticEvidence(
        semantic_profile_id=SEMANTIC_PROFILE,
        provider_id=observation.provider_id,
        probe_nonce=nonce,
        native_attestation_digest=attestation.attestation_digest,
        executed=True,
        passed=passed,
        remote_inference_requests=0,
        checks={"positive_control": passed, "negative_control": passed, "binary_label_schema": passed},
        public_surface_provider_free=True,
        detail={"readiness_controls": len(readiness.get("results", []))},
    )
    return PlatformCapabilityCandidate("macos", attestation, semantic)


def _host(registry, contract, authorization, *, native_candidate=None, native_handler=None, nonce: str):
    verifier = CrossPlatformCapabilityVerifier(
        NativeCapabilityVerifier(NativeCapabilityTrustStore([CHROME_ADAPTER])),
        trusted_platform_ids=("macos",),
    )
    host = UnifiedCapabilityHost(
        portable_verifier=verifier,
        managed_registry=registry,
        host_platform_id="macos",
        expected_nonce=nonce,
    )
    candidates = (native_candidate,) if native_candidate is not None else ()
    handlers = (
        {native_candidate.semantic_evidence.evidence_digest: native_handler}
        if native_candidate is not None and native_handler is not None else {}
    )
    host.register(UnifiedCapabilitySpec(
        contract,
        candidates,
        handlers,
        {IMPLEMENTATION_ID: authorization},
    ))
    return host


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

    native_host = _host(registry, contract, authorization, native_candidate=candidate, native_handler=native_handler, nonce=nonce)
    managed_host = _host(registry, contract, authorization, nonce=nonce)
    native_rows = []
    managed_rows = []
    for text, expected in frozen_eval():
        program = _program(contract, text, expected)
        native_result = CapabilityDataflowVM(native_host, lease_resolver=native_host).run(program)
        native_route = native_host.invocation_audit[-1]["route"]
        native_rows.append({
            "text": text, "expected": expected, "label": native_result.output,
            "route": native_route, "program_digest": program.digest,
            "execution_graph_digest": native_result.execution_graph_digest,
            "verification_chain_digest": native_result.verification_chain_digest,
            "passed": native_result.output == expected and native_route == "native",
        })
    native_pre_managed = {
        "artifact_acquisitions": base.acquisition_calls,
        "http_requests": len(server.requests),
        "managed_neural_inferences": loader.inference_calls,
    }
    for text, expected in frozen_eval():
        program = _program(contract, text, expected)
        managed_result = CapabilityDataflowVM(managed_host, lease_resolver=managed_host).run(program)
        managed_route = managed_host.invocation_audit[-1]["route"]
        managed_rows.append({
            "text": text, "expected": expected, "label": managed_result.output,
            "route": managed_route, "program_digest": program.digest,
            "execution_graph_digest": managed_result.execution_graph_digest,
            "verification_chain_digest": managed_result.verification_chain_digest,
            "passed": managed_result.output == expected and managed_route == "managed",
        })
    paired = all(
        n["label"] == m["label"]
        and n["program_digest"] == m["program_digest"]
        and n["execution_graph_digest"] == m["execution_graph_digest"]
        and n["verification_chain_digest"] == m["verification_chain_digest"]
        for n, m in zip(native_rows, managed_rows)
    )
    return {
        "passed": bool(
            len(native_rows) == len(managed_rows) == 8
            and all(row["passed"] for row in native_rows + managed_rows)
            and paired
            and native_pre_managed == {
                "artifact_acquisitions": 0, "http_requests": 0, "managed_neural_inferences": 0
            }
            and base.acquisition_calls == 2
            and base.commits == 2
            and len(server.requests) == 2
            and loader.inference_calls == 8
        ),
        "contract_digest": contract.digest,
        "native_eval_rows": native_rows,
        "managed_eval_rows": managed_rows,
        "same_program_and_graph_for_all_cases": paired,
        "native_before_managed": native_pre_managed,
        "managed_artifact_acquisitions": base.acquisition_calls,
        "managed_artifact_commits": base.commits,
        "managed_http_requests": len(server.requests),
        "managed_neural_inferences": loader.inference_calls,
        "native_bind_preferred_route": native_host.last_bind_audit.get("preferred_route"),
        "managed_bind_preferred_route": managed_host.last_bind_audit.get("preferred_route"),
        "native_attestation_digest": candidate.native_attestation.attestation_digest,
        "native_semantic_evidence_digest": candidate.semantic_evidence.evidence_digest,
        "managed_semantic_evidence_digest": authorization.evidence.digest,
        "external_ai_api_calls": 0,
    }


def run_live(*, allow_platform_download: bool = False, headless: bool = False) -> dict:
    payloads = asset_payloads()
    with tempfile.TemporaryDirectory(prefix="vdnc-exp058-") as td:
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
    report = run_live(
        allow_platform_download=args.allow_platform_download,
        headless=args.headless,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"experiment": 58, "result": report}, indent=2, ensure_ascii=False) + "\n")
    integration = report.get("integration") or {}
    print(json.dumps({
        "experiment": 58,
        "passed": report.get("passed"),
        "status": report.get("status"),
        "native_eval_passed": report.get("eval_passed"),
        "managed_eval_passed": sum(row.get("passed", False) for row in integration.get("managed_eval_rows", [])),
        "same_program_and_graph_for_all_cases": integration.get("same_program_and_graph_for_all_cases"),
        "reason": report.get("reason"),
    }, ensure_ascii=False))
    if not report.get("passed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
