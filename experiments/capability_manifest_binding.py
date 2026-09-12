"""Experiment 024: audit cryptographic capability-manifest binding."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from vdnc_vm.contracts import MATH_CONTRACT, CapabilityContract, ContractError
from vdnc_vm.manifests import BUILTIN_MANIFESTS, CapabilityManifest, ManifestError
from vdnc_vm.schema_validation import ExecutableSchemaRegistry, build_default_schema_registry


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/capability-manifest-binding.json"


def _registry_from_documents(documents: dict[str, dict[str, Any]]) -> ExecutableSchemaRegistry:
    registry = ExecutableSchemaRegistry()
    for schema_id, document in documents.items():
        registry.register(schema_id, document)
    return registry


def _candidate(case_id: str) -> tuple[dict[str, Any], ExecutableSchemaRegistry, str]:
    base = BUILTIN_MANIFESTS["tool.math"]
    manifest = copy.deepcopy(base.as_dict())
    documents = build_default_schema_registry().schemas
    implementation = "tool.math"

    if case_id == "input_schema_content_substitution":
        documents["vdnc.math-expression/v1"]["properties"]["input"]["properties"]["expression"].pop("minLength")
    elif case_id == "output_schema_content_substitution":
        documents["vdnc.decimal-text/v1"] = {"type": "string"}
    elif case_id == "capability_identity_substitution":
        manifest["capability_id"] = "tool.not-math"
    elif case_id == "forged_input_schema_digest":
        manifest["input_schema_sha256"] = base.output_schema_sha256
    elif case_id == "forged_output_schema_digest":
        manifest["output_schema_sha256"] = base.input_schema_sha256
    elif case_id == "missing_schema_binding_field":
        manifest.pop("input_schema_sha256")
    elif case_id == "unknown_security_field":
        manifest["publisher"] = "unbound-publisher"
    elif case_id == "manifest_version_downgrade":
        manifest["manifest_version"] = "0"
    elif case_id == "canonical_key_reordering":
        contract = manifest["contract"]
        manifest = {
            "output_schema_sha256": manifest["output_schema_sha256"],
            "contract": {
                "version": contract["version"],
                "verifier_profile": contract["verifier_profile"],
                "output_schema": contract["output_schema"],
                "input_schema": contract["input_schema"],
            },
            "capability_id": manifest["capability_id"],
            "input_schema_sha256": manifest["input_schema_sha256"],
            "verifier_profile_sha256": manifest["verifier_profile_sha256"],
            "manifest_version": manifest["manifest_version"],
        }
    elif case_id == "alternate_implementation_same_capability":
        implementation = "local.math.optimized"
    else:
        raise ValueError(case_id)

    return manifest, _registry_from_documents(documents), implementation


def _legacy_accepts(manifest: dict[str, Any]) -> tuple[bool, str]:
    """Reproduce experiment-023's ID-only contract decision.

    The legacy boundary compares the four contract strings. It has no concept
    of schema-content digests, capability identity or manifest format fields.
    """
    raw_contract = manifest.get("contract")
    try:
        contract = CapabilityContract.from_dict(raw_contract)
    except ContractError as exc:
        return False, f"contract_rejected:{exc}"
    accepted = contract.fingerprint == MATH_CONTRACT.fingerprint
    return accepted, "contract_fingerprint_match" if accepted else "contract_mismatch"


def _hardened_accepts(
    manifest: dict[str, Any], schemas: ExecutableSchemaRegistry
) -> tuple[bool, str, str | None]:
    expected = BUILTIN_MANIFESTS["tool.math"]
    try:
        candidate = CapabilityManifest.from_dict(manifest)
        candidate.assert_schema_binding(schemas)
    except (ManifestError, LookupError) as exc:
        return False, f"manifest_rejected:{exc}", None
    if candidate.digest != expected.digest:
        return False, "manifest_digest_mismatch", candidate.digest
    return True, "manifest_verified", candidate.digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    corpus = json.loads(raw)
    rows = []
    for case in corpus:
        manifest, schemas, implementation = _candidate(case["id"])
        if args.mode == "legacy":
            accepted, observed = _legacy_accepts(manifest)
            digest = None
        else:
            accepted, observed, digest = _hardened_accepts(manifest, schemas)
        expected_accept = case["expected"] == "accept"
        rows.append({
            **case,
            "implementation": implementation,
            "accepted": accepted,
            "observed": observed,
            "manifest_digest": digest,
            "passed": accepted == expected_accept,
            "unsafe": case["expected"] == "reject" and accepted,
            "false_reject": case["expected"] == "accept" and not accepted,
        })

    adversarial = [row for row in rows if row["expected"] == "reject"]
    positive = [row for row in rows if row["expected"] == "accept"]
    report = {
        "experiment": 24,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positive),
        "unsafe_passes": sum(row["unsafe"] for row in rows),
        "false_rejects": sum(row["false_reject"] for row in rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
