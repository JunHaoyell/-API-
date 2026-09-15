from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.capability_dataflow_fixture import composed_program, host_for, lease_for
from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowProgram, CapabilityDataflowStaticVerifier, CapabilityDataflowVM
from vdnc_vm.portable_capability import PortableCapabilityLease


def static_reject(data) -> bool:
    try:
        p = CapabilityDataflowProgram.from_dict(data)
    except CapabilityDataflowError:
        return True
    return not CapabilityDataflowStaticVerifier().verify(p).passed


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--output", required=True); args = ap.parse_args()
    p = composed_program()
    results = []
    def add(name, passed, **detail): results.append({"name": name, "passed": bool(passed), **detail})

    provider_pairs = [("apple", "chrome"), ("chrome", "aion"), ("foundry", "apple")]
    executions = []
    for i, (pa, pb) in enumerate(provider_pairs):
        a, b = lease_for("producer", f"a{i}"), lease_for("consumer", f"b{i}")
        r = CapabilityDataflowVM(host_for(a, b, producer_provider=pa, consumer_provider=pb)).run(p, {"producer": a, "consumer": b})
        executions.append(r)
    add("same_bytecode_executes_across_provider_pairs", all(r.output == {"result": 7} for r in executions))
    add("program_digest_provider_independent", len({r.program_digest for r in executions}) == 1)
    add("execution_graph_digest_provider_independent_for_same_semantics", len({r.execution_graph_digest for r in executions}) == 1)
    add("public_result_provider_blind", all(not ({"provider", "provider_id", "model", "backend", "opaque_handle"} & set(r.as_dict())) for r in executions))

    d = copy.deepcopy(p.as_dict()); d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%raw_extract"}
    add("raw_output_to_downstream_invoke_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][4]["args"]["request"]["payload"]["input"] = {"x": [{"$ref": "%raw_extract"}]}
    add("nested_raw_output_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][2]["args"]["request"]["payload"]["future"] = {"$ref": "%verified_transform"}
    add("forward_dataflow_ref_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%producer_lease"}
    add("lease_register_cannot_be_data_input", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%verified_extract", "path": "value", "extra": 1}
    add("malformed_ref_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][4]["args"]["provider_id"] = "chrome"
    add("provider_metadata_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][4] = {"op": "network.post", "args": {"url": "https://example.invalid"}}
    add("network_opcode_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][4] = {"op": "apple.foundation.generate", "args": {}}
    add("vendor_opcode_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"][-1] = {"op": "ret", "args": {"src": "%raw_transform"}}
    add("raw_final_return_rejected", static_reject(d))
    d = copy.deepcopy(p.as_dict()); d["instructions"].pop(3)
    add("missing_first_verification_rejected", static_reject(d))

    a, b = lease_for("producer", "good"), lease_for("consumer", "badrelation")
    bad_host = host_for(a, b, producer_provider="chrome", consumer_provider="aion", consumer_delta=1)
    try:
        CapabilityDataflowVM(bad_host).run(p, {"producer": a, "consumer": b}); ok = False
    except CapabilityDataflowError as e:
        ok = "field_equals_ref:mismatch" in str(e)
    add("relational_verification_blocks_semantic_drift", ok and bad_host.invocations == 2)

    # Static rejection must happen before any neural invocation.
    d = copy.deepcopy(p.as_dict()); d["instructions"][4]["args"]["request"]["payload"]["input"] = {"$ref": "%raw_extract"}
    bad_program = CapabilityDataflowProgram.from_dict(d)
    a, b = lease_for("producer", "zero"), lease_for("consumer", "zero")
    host = host_for(a, b, producer_provider="apple", consumer_provider="chrome")
    try: CapabilityDataflowVM(host).run(bad_program, {"producer": a, "consumer": b})
    except CapabilityDataflowError: pass
    add("static_rejection_has_zero_capability_invocations", host.invocations == 0)

    # Lease contracts are checked before invocation.
    a = lease_for("producer", "mismatch")
    b = lease_for("consumer", "good")
    wrong_a = PortableCapabilityLease(a.capability_id, "0"*64, a.semantic_profile_id, a.semantic_evidence_digest, a.opaque_handle)
    host = host_for(wrong_a, b, producer_provider="internal", consumer_provider="internal")
    try: CapabilityDataflowVM(host).run(p, {"producer": wrong_a, "consumer": b}); ok = False
    except CapabilityDataflowError as e: ok = "lease_contract_digest_mismatch" in str(e)
    add("producer_contract_mismatch_rejected_preinvoke", ok and host.invocations == 0)

    a = lease_for("producer", "good2")
    b = lease_for("consumer", "mismatch2")
    wrong_b = PortableCapabilityLease(b.capability_id, b.contract_digest, "other.profile", b.semantic_evidence_digest, b.opaque_handle)
    host = host_for(a, wrong_b, producer_provider="internal", consumer_provider="internal")
    try: CapabilityDataflowVM(host).run(p, {"producer": a, "consumer": wrong_b}); ok = False
    except CapabilityDataflowError as e: ok = "lease_semantic_profile_mismatch" in str(e)
    add("consumer_profile_mismatch_rejected_before_neural_stage", ok and host.invocations == 0)

    # User prompt is opaque user data and may mention provider names without locking metadata.
    q = composed_program("Apple Chrome Aion are words in user content; ticket number 7.")
    add("user_content_provider_words_allowed", CapabilityDataflowStaticVerifier().verify(q).passed)

    # A valid verified ref is allowed and actually resolves to the upstream object.
    a, b = lease_for("producer", "resolve"), lease_for("consumer", "resolve")
    host = host_for(a, b, producer_provider="x", consumer_provider="y", produced_value=13)
    r = CapabilityDataflowVM(host).run(composed_program("ticket 13"), {"producer": a, "consumer": b})
    add("verified_value_resolves_into_downstream_request", r.output == {"result": 13})

    # Graph digest is sensitive to semantic output change, but not provider identity.
    a1, b1 = lease_for("producer", "v7"), lease_for("consumer", "v7")
    a2, b2 = lease_for("producer", "v8"), lease_for("consumer", "v8")
    r7 = CapabilityDataflowVM(host_for(a1, b1, producer_provider="p", consumer_provider="q", produced_value=7)).run(p, {"producer": a1, "consumer": b1})
    r8 = CapabilityDataflowVM(host_for(a2, b2, producer_provider="p", consumer_provider="q", produced_value=8)).run(p, {"producer": a2, "consumer": b2})
    add("execution_graph_digest_tracks_semantic_values", r7.execution_graph_digest != r8.execution_graph_digest)

    report = {
        "experiment": 52,
        "boundary": "taint-safe verified neural dataflow + relational verification + provider-blind composition",
        "total": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "failed": sum(1 for r in results if not r["passed"]),
        "program_digest": p.digest,
        "api_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: report[k] for k in ("experiment", "boundary", "total", "passed", "failed", "program_digest", "api_calls")}, ensure_ascii=False))

if __name__ == "__main__": main()
