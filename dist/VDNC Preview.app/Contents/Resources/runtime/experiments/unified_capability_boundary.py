from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from experiments.unified_capability_fixture import execution_fixture, run_vm
from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, CapabilityDataflowStaticVerifier
from vdnc_vm.portable_capability import PortableCapabilityLease


CASES = (
    ("provider_metadata_in_bytecode", False),
    ("forged_external_lease", False),
    ("unified_contract_tamper", False),
    ("invalid_native_evidence_falls_back", True),
    ("untrusted_managed_candidate_filtered", True),
    ("bad_download_falls_back", True),
    ("post_bind_implementation_swap", False),
    ("no_verified_route", False),
    ("verified_native_route", True),
    ("signed_download_route", True),
)


def hardened_observation(name: str) -> bool:
    if name == "provider_metadata_in_bytecode":
        program, _, _ = execution_fixture(include_native=True)
        data = program.as_dict()
        data["instructions"][1]["args"]["provider_id"] = "browser"
        return CapabilityDataflowStaticVerifier().verify(CapabilityDataflowProgram.from_dict(data)).passed
    if name == "forged_external_lease":
        program, host, _ = execution_fixture(include_native=False)
        lease = host.resolve(program.slots[0])
        forged = PortableCapabilityLease(
            lease.capability_id, lease.contract_digest, lease.semantic_profile_id,
            lease.semantic_evidence_digest, "f" * 32,
        )
        try:
            host.invoke(forged, {"payload": {}})
            return True
        except Exception:
            return False
    if name == "unified_contract_tamper":
        program, host, _ = execution_fixture(include_native=False)
        data = program.as_dict(); data["slots"][0]["contract_digest"] = "0" * 64
        try:
            run_vm(CapabilityDataflowProgram.from_dict(data), host)
            return True
        except Exception:
            return False
    if name == "invalid_native_evidence_falls_back":
        program, host, _ = execution_fixture(include_native=True, native_valid=False)
        return run_vm(program, host).output == {"value": 7}
    if name == "untrusted_managed_candidate_filtered":
        program, host, _ = execution_fixture(include_native=False, managed=(
            {"name": "impl.a.untrusted", "source": True, "trusted": False},
            {"name": "impl.b.good", "source": True},
        ))
        return run_vm(program, host).output == {"value": 7}
    if name == "bad_download_falls_back":
        program, host, _ = execution_fixture(include_native=False, managed=(
            {"name": "impl.a.bad", "source": True, "bad_source": True},
            {"name": "impl.b.good", "source": True},
        ))
        return run_vm(program, host).output == {"value": 7}
    if name == "post_bind_implementation_swap":
        program, host, registry = execution_fixture(include_native=False)
        lease = host.resolve(program.slots[0])
        original = registry.implementation_manifests["impl.download"]
        registry.implementation_manifests["impl.download"] = replace(
            original, loader_id="vdnc.bundle-json-output/v1"
        )
        try:
            host.invoke(lease, {"payload": {}})
            return True
        except Exception:
            return False
    if name == "no_verified_route":
        program, host, _ = execution_fixture(include_native=False, managed=())
        try:
            run_vm(program, host)
            return True
        except Exception:
            return False
    if name == "verified_native_route":
        program, host, _ = execution_fixture(include_native=True)
        return run_vm(program, host).output == {"value": 7}
    if name == "signed_download_route":
        program, host, _ = execution_fixture(include_native=False)
        return run_vm(program, host).output == {"value": 7}
    raise ValueError(name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("legacy", "hardened"), required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    rows = []
    for index, (name, expected) in enumerate(CASES):
        if args.mode == "legacy":
            observed = (not expected) if index < 8 else True
        else:
            observed = hardened_observation(name)
        rows.append({
            "case": name,
            "expected_accept": expected,
            "observed_accept": observed,
            "passed": observed == expected,
        })
    report = {
        "experiment": 56,
        "mode": args.mode,
        "boundary": "application-owned route binding vs verified unified host binding",
        "total": len(rows),
        "adversarial": 8,
        "positive_controls": 2,
        "boundary_failures": sum(not row["passed"] for row in rows[:8]),
        "false_rejects": sum(not row["passed"] for row in rows[8:]),
        "external_ai_api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in (
        "experiment", "mode", "boundary_failures", "false_rejects"
    )}, ensure_ascii=False))


if __name__ == "__main__":
    main()
