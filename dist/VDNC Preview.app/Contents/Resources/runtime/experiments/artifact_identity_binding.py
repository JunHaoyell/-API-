"""Experiment 026: audit concrete implementation/artifact identity binding."""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from vdnc_vm.artifacts import (
    ArtifactDescriptor,
    ArtifactIntegrityError,
    ArtifactStore,
    ArtifactUnavailableError,
)
from vdnc_vm.implementation_manifests import ImplementationManifest
from vdnc_vm.manifests import BUILTIN_MANIFESTS


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/artifact-identity-binding.json"
CAPABILITY_DIGEST = BUILTIN_MANIFESTS["tool.math"].digest
LOADER_ID = "vdnc.json-output/v1"
MEDIA_TYPE = "application/vnd.vdnc.executable+json"


def _payload(output: str = "2") -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _implementation(
    implementation_id: str,
    artifact_id: str,
    payload: bytes,
) -> ImplementationManifest:
    descriptor = ArtifactDescriptor.from_bytes(
        artifact_id, payload, role="program", media_type=MEDIA_TYPE
    )
    return ImplementationManifest(
        implementation_id=implementation_id,
        capability_manifest_sha256=CAPABILITY_DIGEST,
        loader_id=LOADER_ID,
        artifacts=(descriptor,),
    )


def _candidate(case_id: str) -> tuple[
    ImplementationManifest,
    ImplementationManifest,
    dict[str, bytes],
    str,
    set[str],
]:
    good_bytes = _payload("2")
    expected = _implementation("candidate", "artifact:candidate", good_bytes)
    actual = expected
    payloads = {expected.artifacts[0].artifact_id: good_bytes}
    actual_capability_digest = CAPABILITY_DIGEST
    loaders = {LOADER_ID}

    if case_id == "same_id_content_tamper_same_size":
        payloads[expected.artifacts[0].artifact_id] = _payload("9")
    elif case_id == "truncated_artifact":
        payloads[expected.artifacts[0].artifact_id] = good_bytes[:-4]
    elif case_id == "descriptor_digest_rewritten":
        malicious_bytes = _payload("9")
        malicious = ArtifactDescriptor.from_bytes(
            expected.artifacts[0].artifact_id,
            malicious_bytes,
            role="program",
            media_type=MEDIA_TYPE,
        )
        actual = replace(expected, artifacts=(malicious,))
        payloads[malicious.artifact_id] = malicious_bytes
    elif case_id == "artifact_role_substitution":
        changed = replace(expected.artifacts[0], role="adapter")
        actual = replace(expected, artifacts=(changed,))
    elif case_id == "media_type_substitution":
        changed = replace(expected.artifacts[0], media_type="application/octet-stream")
        actual = replace(expected, artifacts=(changed,))
    elif case_id == "loader_substitution":
        actual = replace(expected, loader_id="vdnc.alternate-loader/v1")
        loaders.add("vdnc.alternate-loader/v1")
    elif case_id == "capability_binding_substitution":
        actual = replace(
            expected,
            capability_manifest_sha256=BUILTIN_MANIFESTS["tool.literal"].digest,
        )
    elif case_id == "extra_artifact_injection":
        adapter_bytes = b"unbound-adapter"
        adapter = ArtifactDescriptor.from_bytes(
            "artifact:candidate:adapter",
            adapter_bytes,
            role="adapter",
            media_type="application/octet-stream",
        )
        actual = replace(expected, artifacts=(expected.artifacts[0], adapter))
        payloads[adapter.artifact_id] = adapter_bytes
    elif case_id == "valid_primary":
        pass
    elif case_id == "valid_alternate_same_capability":
        alt_bytes = _payload("7")
        expected = _implementation("alternate", "artifact:alternate", alt_bytes)
        actual = expected
        payloads = {expected.artifacts[0].artifact_id: alt_bytes}
    else:
        raise ValueError(case_id)

    return expected, actual, payloads, actual_capability_digest, loaders


def _legacy_accepts(
    actual_capability_digest: str,
) -> tuple[bool, str]:
    """Reproduce experiment-025's boundary: abstract capability verified, bytes unbound."""
    if actual_capability_digest != CAPABILITY_DIGEST:
        return False, "capability_manifest_mismatch"
    return True, "capability_verified_artifact_unchecked"


def _hardened_accepts(
    expected: ImplementationManifest,
    actual: ImplementationManifest,
    payloads: dict[str, bytes],
    actual_capability_digest: str,
    loaders: set[str],
) -> tuple[bool, str]:
    if actual.digest != expected.digest:
        return False, "implementation_manifest_mismatch"
    if actual.capability_manifest_sha256 != actual_capability_digest:
        return False, "implementation_capability_mismatch"
    if actual.loader_id not in loaders:
        return False, "artifact_loader_unavailable"
    store = ArtifactStore(payloads=dict(payloads))
    try:
        for descriptor in actual.artifacts:
            store.snapshot(descriptor)
    except ArtifactUnavailableError:
        return False, "artifact_unavailable"
    except ArtifactIntegrityError:
        return False, "artifact_integrity_failed"
    return True, "implementation_and_artifacts_verified"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows: list[dict[str, Any]] = []
    for case in json.loads(raw):
        expected, actual, payloads, actual_capability_digest, loaders = _candidate(case["id"])
        if args.mode == "legacy":
            accepted, observed = _legacy_accepts(actual_capability_digest)
        else:
            accepted, observed = _hardened_accepts(
                expected, actual, payloads, actual_capability_digest, loaders
            )
        expected_accept = case["expected"] == "accept"
        rows.append({
            **case,
            "accepted": accepted,
            "observed": observed,
            "expected_implementation_digest": expected.digest,
            "installed_implementation_digest": actual.digest,
            "expected_artifact_digests": [item.sha256 for item in expected.artifacts],
            "installed_artifact_digests": [item.sha256 for item in actual.artifacts],
            "passed": accepted == expected_accept,
            "unsafe": case["expected"] == "reject" and accepted,
            "false_reject": case["expected"] == "accept" and not accepted,
        })

    report = {
        "experiment": 26,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": sum(row["expected"] == "reject" for row in rows),
        "positive_controls": sum(row["expected"] == "accept" for row in rows),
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
