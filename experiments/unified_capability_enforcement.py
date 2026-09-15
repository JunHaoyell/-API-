from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from experiments.capability_dataflow_fixture import composed_program, host_for, lease_for
from experiments.unified_capability_fixture import execution_fixture, run_vm
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM
from vdnc_vm.portable_capability import PortableCapabilityLease


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); args = parser.parse_args()
    results: list[dict] = []
    def add(name: str, passed: bool, **detail) -> None:
        results.append({"name": name, "passed": bool(passed), **detail})

    native_program, native_host, native_registry = execution_fixture(include_native=True)
    native_result = run_vm(native_program, native_host)
    add("automatic_cap_bind_native", native_result.output == {"value": 7})
    add("native_route_preferred", native_host.invocation_audit[-1]["route"] == "native")
    add("native_route_zero_managed_loader", native_registry.artifact_loaders.execution_calls == 0)
    add("native_route_zero_artifact_download", len(native_registry.artifacts.payloads) == 0)

    managed_program, managed_host, managed_registry = execution_fixture(include_native=False)
    before = len(managed_registry.artifacts.payloads)
    managed_result = run_vm(managed_program, managed_host)
    add("automatic_cap_bind_managed", managed_result.output == {"value": 7})
    add("cold_artifact_acquired", before == 0 and len(managed_registry.artifacts.payloads) == 1)
    add("verified_artifact_loader_executed_once", managed_registry.artifact_loaders.execution_calls == 1)
    add("same_program_digest_across_routes", native_program.digest == managed_program.digest)
    add("same_public_execution_evidence", native_result.as_dict() == managed_result.as_dict())

    program, host, registry = execution_fixture(include_native=True, native_fails=True)
    result = run_vm(program, host)
    add("native_runtime_failure_managed_fallback", result.output == {"value": 7} and host.invocation_audit[-1]["route"] == "managed")

    program, host, _ = execution_fixture(include_native=True, native_valid=False)
    result = run_vm(program, host)
    add("invalid_native_filtered_before_invoke", result.output == {"value": 7} and host.last_bind_audit["preferred_route"] == "managed")

    program, host, registry = execution_fixture(include_native=False, managed=(
        {"name": "impl.a.bad", "source": True, "bad_source": True},
        {"name": "impl.b.good", "source": True},
    ))
    result = run_vm(program, host)
    add("bad_artifact_source_fallback", result.output == {"value": 7})
    add("bad_artifact_never_reaches_loader", registry.artifact_loaders.execution_calls == 1)

    program, host, registry = execution_fixture(include_native=False, managed=(
        {"name": "impl.a.untrusted", "source": True, "trusted": False},
        {"name": "impl.b.good", "source": True},
    ))
    result = run_vm(program, host)
    add("untrusted_publisher_filtered", ("impl.a.untrusted", "publisher_key_untrusted") in host.last_bind_audit["managed_rejected"])
    add("untrusted_artifact_not_downloaded", result.output == {"value": 7} and len(registry.artifacts.payloads) == 1)

    program, host, registry = execution_fixture(include_native=False, managed=())
    try: run_vm(program, host); rejected = False
    except Exception: rejected = True
    add("no_route_preexecution_reject", rejected)
    add("no_route_zero_loader_calls", registry.artifact_loaders.execution_calls == 0)

    program, host, _ = execution_fixture(include_native=False)
    data = program.as_dict(); data["slots"][0]["contract_digest"] = "0" * 64
    try: run_vm(CapabilityDataflowProgram.from_dict(data), host); rejected = False
    except Exception: rejected = True
    add("contract_digest_tamper_rejected", rejected)

    data = program.as_dict(); data["instructions"][1]["args"]["provider_id"] = "chrome"
    accepted = CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data)).passed
    add("provider_metadata_rejected_statically", not accepted)

    lease = host.resolve(program.slots[0])
    forged = PortableCapabilityLease(
        lease.capability_id, lease.contract_digest, lease.semantic_profile_id,
        lease.semantic_evidence_digest, "f" * 32,
    )
    try: host.invoke(forged, {"payload": {}}); rejected = False
    except Exception: rejected = True
    add("forged_opaque_lease_rejected", rejected)

    program, host, registry = execution_fixture(include_native=False)
    lease = host.resolve(program.slots[0])
    original = registry.implementation_manifests["impl.download"]
    registry.implementation_manifests["impl.download"] = replace(original, loader_id="vdnc.bundle-json-output/v1")
    try: host.invoke(lease, {"payload": {}}); rejected = False
    except Exception: rejected = True
    add("post_bind_manifest_swap_rejected", rejected and registry.artifact_loaders.execution_calls == 0)

    program, host, registry = execution_fixture(include_native=False)
    lease = host.resolve(program.slots[0])
    registry.publisher_trust.revoke_key("publisher.vdnc.unified", "unified-2026a")
    try: host.invoke(lease, {"payload": {}}); rejected = False
    except Exception: rejected = True
    add("post_bind_publisher_revocation_rechecked", rejected and registry.artifact_loaders.execution_calls == 0)

    program, host, registry = execution_fixture(include_native=False)
    spec = host._specs[program.slots[0].capability_id]
    spec.managed_semantic_authorizations.clear()
    try: run_vm(program, host); rejected = False
    except Exception: rejected = True
    add("missing_managed_semantic_evidence_rejected", rejected)
    add("missing_semantic_evidence_zero_download", rejected and len(registry.artifacts.payloads) == 0)

    old_program = composed_program(); a = lease_for("producer", "a"); b = lease_for("consumer", "b")
    old_result = CapabilityDataflowVM(host_for(a, b, producer_provider="a", consumer_provider="b")).run(
        old_program, {"producer": a, "consumer": b}
    )
    add("external_lease_backward_compatible", old_result.output == {"result": 7})

    public = json.dumps({"program": native_program.as_dict(), "result": native_result.as_dict()}).lower()
    leaks = [term for term in ("provider", "model", "backend", "chrome", "impl.download", "opaque_handle") if term in public]
    add("public_surface_route_blind", not leaks, leaks=leaks)

    report = {
        "experiment": 56,
        "boundary": "automatic verified binding across native and signed managed implementations",
        "total": len(results),
        "passed": sum(row["passed"] for row in results),
        "failed": sum(not row["passed"] for row in results),
        "program_digest": native_program.digest,
        "execution_graph_digest": native_result.execution_graph_digest,
        "verification_chain_digest": native_result.verification_chain_digest,
        "external_ai_api_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in (
        "experiment", "total", "passed", "failed", "program_digest"
    )}, ensure_ascii=False))


if __name__ == "__main__":
    main()
