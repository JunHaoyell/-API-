from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from experiments.capability_isa_fixture import CONTRACT_DIGEST, SEMANTIC_PROFILE, generic_program, host_for, lease_for
from vdnc_vm.capability_isa import CapabilityISAError, CapabilityISAProgram, CapabilityISAStaticVerifier, CapabilityISAVM
from vdnc_vm.portable_capability import PortableCapabilityLease


def mutate(program, fn):
    data = copy.deepcopy(program.as_dict())
    fn(data)
    return data


def expect_static_reject(data) -> bool:
    try:
        p = CapabilityISAProgram.from_dict(data)
    except CapabilityISAError:
        return True
    return not CapabilityISAStaticVerifier().verify(p).passed


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    p = generic_program()
    apple = lease_for("apple")
    chrome = lease_for("chrome")
    aion = lease_for("aion")

    results = []
    def add(name, passed, **detail):
        results.append({"name": name, "passed": bool(passed), **detail})

    outputs = []
    for lease, provider in [(apple, "apple.system-language-model"), (chrome, "chrome.language-model"), (aion, "windows.aion")]:
        host = host_for(lease, provider)
        result = CapabilityISAVM(host).run(p, {"textgen": lease})
        outputs.append(result)
    add("same_bytecode_executes_across_three_internal_providers", all(r.output == {"value": 7} for r in outputs))
    add("program_digest_provider_independent", len({r.program_digest for r in outputs}) == 1 and outputs[0].program_digest == p.digest)
    add("provider_replacement_requires_no_bytecode_change", CapabilityISAVM(host_for(aion, "windows.aion")).run(p, {"textgen": aion}).program_digest == p.digest)
    add("public_execution_result_provider_blind", all(not ({"provider_id", "model", "backend", "api_surface"} & set(r.as_dict())) for r in outputs))

    bad = mutate(p, lambda d: d["instructions"].__setitem__(1, {"op": "apple.foundation.generate", "args": {}}))
    add("vendor_opcode_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"].__setitem__(1, {"op": "network.post", "args": {"url": "https://example.invalid"}}))
    add("network_opcode_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"][0]["args"].update({"provider_id": "apple"}))
    add("provider_metadata_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"][0]["args"].update({"opaque_handle": "embedded-secret"}))
    add("embedded_opaque_handle_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"].pop(0))
    add("invoke_without_bind_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"].__setitem__(-1, {"op": "ret", "args": {"src": "%raw"}}))
    add("return_unverified_value_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"][0]["args"].update({"slot": "missing"}))
    add("unknown_slot_rejected", expect_static_reject(bad))
    bad = mutate(p, lambda d: d["instructions"][1]["args"].update({"dst": "%lease"}))
    add("register_redefinition_rejected", expect_static_reject(bad))
    huge = p.as_dict(); huge["instructions"] = huge["instructions"][:-1] + [{"op": "cap.bind", "args": {"slot": "textgen", "dst": f"%x{i}"}} for i in range(40)] + [huge["instructions"][-1]]
    add("instruction_budget_enforced", expect_static_reject(huge))

    wrong_contract = PortableCapabilityLease("neural.text.generate", "0"*64, SEMANTIC_PROFILE, "e", "h")
    host = host_for(wrong_contract, "internal")
    try:
        CapabilityISAVM(host).run(p, {"textgen": wrong_contract}); ok = False
    except CapabilityISAError as e:
        ok = "lease_contract_digest_mismatch" in str(e)
    add("contract_mismatch_rejected_preinvoke", ok and host.invocations == 0)

    wrong_profile = PortableCapabilityLease("neural.text.generate", CONTRACT_DIGEST, "other.profile", "e", "h2")
    host = host_for(wrong_profile, "internal")
    try:
        CapabilityISAVM(host).run(p, {"textgen": wrong_profile}); ok = False
    except CapabilityISAError as e:
        ok = "lease_semantic_profile_mismatch" in str(e)
    add("semantic_profile_mismatch_rejected_preinvoke", ok and host.invocations == 0)

    wrong_cap = PortableCapabilityLease("neural.vision.generate", CONTRACT_DIGEST, SEMANTIC_PROFILE, "e", "h3")
    host = host_for(wrong_cap, "internal")
    try:
        CapabilityISAVM(host).run(p, {"textgen": wrong_cap}); ok = False
    except CapabilityISAError as e:
        ok = "lease_capability_mismatch" in str(e)
    add("capability_mismatch_rejected_preinvoke", ok and host.invocations == 0)

    bad_host = host_for(chrome, "chrome.language-model", value=8)
    try:
        CapabilityISAVM(bad_host).run(p, {"textgen": chrome}); ok = False
    except CapabilityISAError as e:
        ok = "runtime_verification_failed" in str(e)
    add("semantic_output_failure_blocks_return", ok and bad_host.invocations == 1)

    literal_program = generic_program("Explain why Apple fruit varieties differ; return value 7 in the requested object.")
    add("user_payload_may_contain_provider_like_words", CapabilityISAStaticVerifier().verify(literal_program).passed)

    malformed = p.as_dict(); malformed["slots"][0]["provider_id"] = "chrome"
    add("slot_provider_identity_rejected", expect_static_reject(malformed))

    missing_ret = p.as_dict(); missing_ret["instructions"].pop()
    add("missing_return_rejected", expect_static_reject(missing_ret))

    # Prove static failure performs zero capability invocations.
    host = host_for(chrome, "chrome.language-model")
    try:
        CapabilityISAVM(host).run(CapabilityISAProgram.from_dict(mutate(p, lambda d: d["instructions"].pop(0))), {"textgen": chrome})
    except CapabilityISAError:
        pass
    add("static_rejection_has_zero_capability_invocations", host.invocations == 0)

    report = {
        "experiment": 51,
        "boundary": "capability ISA + injected portable lease + mandatory verification before return",
        "total": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "failed": sum(1 for r in results if not r["passed"]),
        "program_digest": p.digest,
        "api_calls": 0,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: report[k] for k in ("experiment", "boundary", "total", "passed", "failed", "program_digest", "api_calls")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
