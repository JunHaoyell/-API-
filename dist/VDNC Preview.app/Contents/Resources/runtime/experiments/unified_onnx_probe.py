from __future__ import annotations

import argparse
import json
import platform
import tempfile
from pathlib import Path

from experiments.capability_resolver_fixture import signer
from experiments.onnxruntime_engine_fixture import (
    CAPABILITY_ID, ONNX_ID, build_registry, expected_digest,
)
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowVM
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.native_capability import NativeCapabilityContract, NativeCapabilityTrustStore, NativeCapabilityVerifier
from vdnc_vm.portable_capability import CrossPlatformCapabilityVerifier, PortableCapabilityRequest
from vdnc_vm.unified_capability import (
    ManagedSemanticAuthorization, ManagedSemanticEvidence, UnifiedCapabilityContract,
    UnifiedCapabilityHost, UnifiedCapabilitySpec,
)


SEMANTIC_PROFILE = "vdnc.transformer.probe.numeric.v1"
IDS = [101, 7592, 2088, 102]


def _host(registry) -> tuple[UnifiedCapabilityHost, UnifiedCapabilityContract]:
    native_request = PortableCapabilityRequest(
        NativeCapabilityContract(
            capability_id=CAPABILITY_ID,
            input_modalities=("tokens",),
            output_modalities=("text",),
            languages=(),
            required_features=("sha256_probe",),
        ),
        SEMANTIC_PROFILE,
    )
    contract = UnifiedCapabilityContract(native_request, BUILTIN_MANIFESTS[CAPABILITY_ID])
    implementation = registry.implementation_manifests[ONNX_ID]
    evidence = ManagedSemanticEvidence(
        semantic_profile_id=SEMANTIC_PROFILE,
        capability_manifest_sha256=contract.managed_manifest.digest,
        implementation_manifest_sha256=implementation.digest,
        executed=True,
        passed=True,
        checks={"frozen_model_numeric_equivalence": True, "canonical_probe_digest": True},
    )
    authorization = ManagedSemanticAuthorization(
        evidence, signer("trusted").sign("managed_semantic_evidence", evidence.digest)
    )
    verifier = CrossPlatformCapabilityVerifier(
        NativeCapabilityVerifier(NativeCapabilityTrustStore()),
        trusted_platform_ids=("macos", "linux"),
    )
    host = UnifiedCapabilityHost(
        portable_verifier=verifier,
        managed_registry=registry,
        host_platform_id="macos" if platform.system() == "Darwin" else "linux",
        expected_nonce="exp057-probe-nonce",
    )
    host.register(UnifiedCapabilitySpec(
        contract,
        managed_semantic_authorizations={ONNX_ID: authorization},
    ))
    return host, contract


def _program(contract: UnifiedCapabilityContract) -> CapabilityDataflowProgram:
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.2",
        "slots": [{
            "name": "probe",
            "capability_id": contract.capability_id,
            "contract_digest": contract.digest,
            "semantic_profile_id": contract.semantic_profile_id,
        }],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "probe", "dst": "%lease"}},
            {"op": "cap.invoke", "args": {
                "lease": "%lease", "dst": "%raw",
                "request": {"payload": {"token_ids": IDS}},
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw", "dst": "%verified",
                "rules": [{"type": "equals", "value": expected_digest(IDS)}],
            }},
            {"op": "ret", "args": {"src": "%verified"}},
        ],
    })


def run_probe(root: Path) -> dict:
    # Cold acquisition reaches the real ONNX Runtime worker through the unified host.
    cold_registry, _ = build_registry(root, onnx_state="source", torch_state="missing")
    cold_host, contract = _host(cold_registry)
    program = _program(contract)
    cold = CapabilityDataflowVM(cold_host, lease_resolver=cold_host).run(program)
    cold_worker = cold_registry.last_isolated_worker_results.get(ONNX_ID, {})
    cold_acquisition_calls = cold_registry.artifact_acquirer.acquisition_calls
    cold_source_opens = cold_registry.artifact_sources.open_calls
    cold_commits = cold_registry.artifact_acquirer.commits

    # Rebuild the VM without any artifact source. The same bytecode must execute
    # from the persistent authenticated cache through a fresh sandboxed worker.
    warm_registry, _ = build_registry(root, onnx_state="missing", torch_state="missing")
    warm_host, warm_contract = _host(warm_registry)
    warm_program = _program(warm_contract)
    warm = CapabilityDataflowVM(warm_host, lease_resolver=warm_host).run(warm_program)
    warm_worker = warm_registry.last_isolated_worker_results.get(ONNX_ID, {})
    warm_acquisition_calls = warm_registry.artifact_acquirer.acquisition_calls
    warm_source_opens = warm_registry.artifact_sources.open_calls

    expected = expected_digest(IDS)
    passed = (
        cold.output == warm.output == expected
        and cold.program_digest == warm.program_digest
        and cold.execution_graph_digest == warm.execution_graph_digest
        and str(cold_worker.get("runtime_family", "")).startswith("ONNX Runtime/")
        and str(warm_worker.get("runtime_family", "")).startswith("ONNX Runtime/")
        and bool(cold_worker.get("platform_sandbox_backend"))
        and bool(warm_worker.get("platform_sandbox_backend"))
        and cold_worker.get("native_inference_calls") == 1
        and warm_worker.get("native_inference_calls") == 1
        and cold_acquisition_calls == cold_source_opens == cold_commits == 1
        and warm_acquisition_calls == warm_source_opens == 0
    )
    return {
        "experiment": 57,
        "passed": passed,
        "program_digest": cold.program_digest,
        "cold_output": cold.output,
        "warm_output": warm.output,
        "expected_output": expected,
        "cold_graph_digest": cold.execution_graph_digest,
        "warm_graph_digest": warm.execution_graph_digest,
        "cold_bind_route": cold_host.last_bind_audit.get("preferred_route"),
        "warm_bind_route": warm_host.last_bind_audit.get("preferred_route"),
        "cold_acquisition_calls": cold_acquisition_calls,
        "cold_source_opens": cold_source_opens,
        "cold_artifact_commits": cold_commits,
        "warm_acquisition_calls": warm_acquisition_calls,
        "warm_source_opens": warm_source_opens,
        "cold_worker": cold_worker,
        "warm_worker": warm_worker,
        "external_ai_api_calls": 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--cache-root")
    args = parser.parse_args()
    if args.cache_root:
        result = run_probe(Path(args.cache_root))
    else:
        with tempfile.TemporaryDirectory(prefix="vdnc-exp057-") as td:
            result = run_probe(Path(td))
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: result[k] for k in (
        "experiment", "passed", "program_digest", "cold_output", "warm_output"
    )}, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
