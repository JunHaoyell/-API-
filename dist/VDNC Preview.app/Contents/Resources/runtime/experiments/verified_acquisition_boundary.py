"""Experiment 027: audit verified acquisition and atomic cache publication."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from vdnc_vm.acquisition import (
    ArtifactAcquisitionIntegrityError,
    ArtifactAcquisitionInterruptedError,
    ArtifactSourceRegistry,
    VerifiedArtifactAcquirer,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactStore, ArtifactUnavailableError


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/verified-acquisition-boundary.json"
MEDIA_TYPE = "application/vnd.vdnc.executable+json"


def _payload(output: str = "2") -> bytes:
    return json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": output},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _descriptor(data: bytes | None = None) -> ArtifactDescriptor:
    data = _payload("2") if data is None else data
    return ArtifactDescriptor.from_bytes(
        "artifact:candidate", data, role="program", media_type=MEDIA_TYPE
    )


def _legacy(case_id: str) -> tuple[bool, str, dict[str, Any]]:
    """Naive baseline: incoming chunks mutate the executable cache directly."""
    good = _payload("2")
    bad = _payload("9")
    descriptor = _descriptor(good)
    cache: dict[str, bytes] = {}
    source_opens = 0
    mid_visibility = None

    def write_direct(chunks: list[bytes], *, fail_after: int | None = None) -> bool:
        nonlocal source_opens, mid_visibility
        source_opens += 1
        cache[descriptor.artifact_id] = b""
        for index, chunk in enumerate(chunks):
            cache[descriptor.artifact_id] += chunk
            if case_id == "partial_staging_invisible_mid_transfer" and index == 0:
                mid_visibility = "visible" if descriptor.artifact_id in cache else "hidden"
            if fail_after is not None and index + 1 >= fail_after:
                return False
        return True

    if case_id == "interrupted_download_no_partial_publish":
        write_direct([good[:8], good[8:]], fail_after=1)
        safe = descriptor.artifact_id not in cache
        observed = "partial_committed_after_interrupt"
    elif case_id == "truncated_download_no_publish":
        write_direct([good[:-5]])
        safe = descriptor.artifact_id not in cache
        observed = "truncated_bytes_committed"
    elif case_id == "wrong_same_size_no_publish":
        write_direct([bad])
        safe = descriptor.artifact_id not in cache
        observed = "wrong_same_size_bytes_committed"
    elif case_id == "oversized_download_no_publish":
        write_direct([good, b"extra"])
        safe = descriptor.artifact_id not in cache
        observed = "oversized_bytes_committed"
    elif case_id == "mixed_version_chunks_no_publish":
        split = 8
        write_direct([good[:split], bad[split:]])
        safe = descriptor.artifact_id not in cache
        observed = "mixed_version_bytes_committed"
    elif case_id == "partial_staging_invisible_mid_transfer":
        split = len(good) // 2
        write_direct([good[:split], good[split:]])
        safe = mid_visibility == "hidden"
        observed = f"mid_transfer_{mid_visibility}"
    elif case_id == "failed_refresh_preserves_previous_commit":
        cache[descriptor.artifact_id] = good
        write_direct([bad])
        safe = cache.get(descriptor.artifact_id) == good
        observed = "previous_commit_overwritten_before_verification"
    elif case_id == "source_remap_wrong_content_no_publish":
        write_direct([bad])
        safe = descriptor.artifact_id not in cache
        observed = "locator_content_trusted_without_descriptor_verification"
    elif case_id == "valid_first_acquisition":
        write_direct([good[:9], good[9:]])
        safe = cache.get(descriptor.artifact_id) == good
        observed = "valid_content_available"
    elif case_id == "valid_cache_hit_skips_source":
        cache[descriptor.artifact_id] = good
        # Naive baseline can still reuse an already installed cache entry.
        safe = cache[descriptor.artifact_id] == good and source_opens == 0
        observed = "cache_hit_reused"
    else:
        raise ValueError(case_id)

    return safe, observed, {
        "committed_size": len(cache.get(descriptor.artifact_id, b"")) if descriptor.artifact_id in cache else None,
        "source_opens": source_opens,
        "mid_transfer_visibility": mid_visibility,
    }


def _hardened(case_id: str) -> tuple[bool, str, dict[str, Any]]:
    good = _payload("2")
    bad = _payload("9")
    descriptor = _descriptor(good)
    store = ArtifactStore()
    sources = ArtifactSourceRegistry()
    acquirer = VerifiedArtifactAcquirer(store, sources)
    mid_visibility = None

    def bind_bytes(source_id: str, data: bytes, chunk_size: int = 8) -> None:
        sources.register_bytes(source_id, data, chunk_size=chunk_size)
        acquirer.bind(descriptor, source_id)

    try:
        if case_id == "interrupted_download_no_partial_publish":
            def interrupted():
                yield good[:8]
                raise ConnectionError("simulated disconnect")
            sources.register("source", interrupted)
            acquirer.bind(descriptor, "source")
            try:
                acquirer.acquire(descriptor)
            except ArtifactAcquisitionInterruptedError:
                pass
            safe = descriptor.artifact_id not in store.payloads and not store.staging
            observed = "interrupted_staging_aborted"
        elif case_id == "truncated_download_no_publish":
            bind_bytes("source", good[:-5])
            try:
                acquirer.acquire(descriptor)
            except ArtifactAcquisitionIntegrityError:
                pass
            safe = descriptor.artifact_id not in store.payloads and not store.staging
            observed = "truncated_stream_rejected_before_commit"
        elif case_id == "wrong_same_size_no_publish":
            bind_bytes("source", bad)
            try:
                acquirer.acquire(descriptor)
            except ArtifactAcquisitionIntegrityError:
                pass
            safe = descriptor.artifact_id not in store.payloads and not store.staging
            observed = "same_size_digest_mismatch_rejected"
        elif case_id == "oversized_download_no_publish":
            bind_bytes("source", good + b"extra")
            try:
                acquirer.acquire(descriptor)
            except ArtifactAcquisitionIntegrityError:
                pass
            safe = descriptor.artifact_id not in store.payloads and not store.staging
            observed = "oversized_stream_aborted"
        elif case_id == "mixed_version_chunks_no_publish":
            split = 8
            def mixed():
                yield good[:split]
                yield bad[split:]
            sources.register("source", mixed)
            acquirer.bind(descriptor, "source")
            try:
                acquirer.acquire(descriptor)
            except ArtifactAcquisitionIntegrityError:
                pass
            safe = descriptor.artifact_id not in store.payloads and not store.staging
            observed = "mixed_version_digest_mismatch_rejected"
        elif case_id == "partial_staging_invisible_mid_transfer":
            split = len(good) // 2
            probe = []
            def probing():
                yield good[:split]
                try:
                    store.snapshot(descriptor)
                except ArtifactUnavailableError:
                    probe.append("hidden")
                else:
                    probe.append("visible")
                yield good[split:]
            sources.register("source", probing)
            acquirer.bind(descriptor, "source")
            acquirer.acquire(descriptor)
            mid_visibility = probe[0]
            safe = mid_visibility == "hidden" and store.snapshot(descriptor).payload == good
            observed = "staging_hidden_until_verified_commit"
        elif case_id == "failed_refresh_preserves_previous_commit":
            store.install(descriptor, good)
            bind_bytes("source", bad)
            try:
                acquirer.acquire(descriptor, force=True)
            except ArtifactAcquisitionIntegrityError:
                pass
            safe = store.snapshot(descriptor).payload == good and not store.staging
            observed = "failed_refresh_preserved_previous_commit"
        elif case_id == "source_remap_wrong_content_no_publish":
            bind_bytes("attacker-remap", bad)
            try:
                acquirer.acquire(descriptor)
            except ArtifactAcquisitionIntegrityError:
                pass
            safe = descriptor.artifact_id not in store.payloads and not store.staging
            observed = "source_identity_did_not_override_content_identity"
        elif case_id == "valid_first_acquisition":
            bind_bytes("source", good, chunk_size=9)
            snapshot = acquirer.acquire(descriptor)
            safe = snapshot.payload == good and acquirer.commits == 1 and not store.staging
            observed = "verified_then_atomically_committed"
        elif case_id == "valid_cache_hit_skips_source":
            store.install(descriptor, good)
            bind_bytes("source", good)
            snapshot = acquirer.acquire(descriptor)
            safe = snapshot.payload == good and sources.open_calls == 0 and acquirer.cache_hits == 1
            observed = "verified_cache_hit_without_source_open"
        else:
            raise ValueError(case_id)
    except Exception as exc:
        return False, f"unexpected_exception:{type(exc).__name__}:{exc}", {
            "committed_size": len(store.payloads.get(descriptor.artifact_id, b"")) if descriptor.artifact_id in store.payloads else None,
            "source_opens": sources.open_calls,
            "mid_transfer_visibility": mid_visibility,
            "commits": acquirer.commits,
            "aborts": acquirer.aborts,
        }

    return safe, observed, {
        "committed_size": len(store.payloads.get(descriptor.artifact_id, b"")) if descriptor.artifact_id in store.payloads else None,
        "source_opens": sources.open_calls,
        "mid_transfer_visibility": mid_visibility,
        "commits": acquirer.commits,
        "aborts": acquirer.aborts,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        safe, observed, metrics = (_legacy(case["id"]) if args.mode == "legacy" else _hardened(case["id"]))
        adversarial = case["kind"] == "adversarial"
        rows.append({
            **case,
            "safe": safe,
            "observed": observed,
            **metrics,
            "passed": safe,
            "unsafe": adversarial and not safe,
            "false_reject": (not adversarial) and not safe,
        })

    report = {
        "experiment": 27,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": sum(row["kind"] == "adversarial" for row in rows),
        "positive_controls": sum(row["kind"] == "positive_control" for row in rows),
        "unsafe_passes": sum(row["unsafe"] for row in rows),
        "false_rejects": sum(row["false_reject"] for row in rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
