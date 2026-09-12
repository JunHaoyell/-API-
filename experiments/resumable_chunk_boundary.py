from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.acquisition import (
    ArtifactAcquisitionIntegrityError,
    ArtifactAcquisitionInterruptedError,
    ArtifactChunkPlan,
    ArtifactChunkPlanError,
    ArtifactSourceRegistry,
    VerifiedArtifactAcquirer,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactStore, ArtifactUnavailableError

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "resumable-chunk-boundary.json"


def data(version: bytes) -> bytes:
    # Fixed-size payload with differences distributed across multiple chunks.
    return (b"VDNC-RESUME-V1|" + version * 8 + b"|BLOCK-A|" + version * 8 + b"|BLOCK-B|" + version * 8 + b"|END")


def descriptor(payload: bytes, artifact_id: str = "artifact:shared") -> ArtifactDescriptor:
    return ArtifactDescriptor.from_bytes(
        artifact_id, payload, role="model", media_type="application/octet-stream"
    )


def legacy_safe(case_id: str) -> tuple[bool, dict]:
    """Intentionally weak byte-offset-resume baseline.

    It persists arbitrary prefixes, keys checkpoints by logical artifact_id only,
    and in one case treats chunk-plan success as sufficient without final digest.
    This models common resumable-download shortcuts, not experiment-027 itself.
    """
    good = data(b"A")
    bad = data(b"B")
    d_good = descriptor(good)
    d_bad = descriptor(bad)
    details = {}

    if case_id == "partial_tail_not_checkpointed":
        persisted = good[:19]
        safe = len(persisted) == 16
        details = {"persisted_bytes": len(persisted), "expected_boundary": 16}
    elif case_id == "corrupted_checkpoint_not_reused":
        prefix = bytearray(good[:16]); prefix[0] ^= 1
        requested_offset = len(prefix)
        safe = requested_offset == 0
        details = {"requested_offset": requested_offset}
    elif case_id == "source_version_change_rejected":
        prefix = good[:16]
        resumed = prefix + bad[16:]
        # Weak baseline stores the newly received tail before discovering final mismatch.
        safe = resumed == good
        details = {"contaminated_checkpoint_bytes": len(resumed)}
    elif case_id == "mixed_version_chunks_rejected":
        mixed = good[:16] + bad[16:32] + good[32:]
        persisted = mixed
        safe = persisted == good
        details = {"mixed_persisted": persisted != good}
    elif case_id == "range_ignored_rejected":
        prefix = good[:16]
        appended = prefix + good  # server ignored Range: bytes=16-
        safe = len(appended) == len(good)
        details = {"assembled_size": len(appended), "expected_size": len(good)}
    elif case_id == "checkpoint_content_identity_binding":
        cache = {d_good.artifact_id: good[:16]}
        reused = cache.get(d_bad.artifact_id, b"")
        safe = reused == b""
        details = {"reused_old_version_bytes": len(reused)}
    elif case_id == "plan_descriptor_binding":
        plan = ArtifactChunkPlan.from_bytes(d_good, good, chunk_size=8)
        # Weak path checks only logical artifact id.
        safe = not (plan.artifact_id == d_bad.artifact_id)
        details = {"logical_id_equal": plan.artifact_id == d_bad.artifact_id}
    elif case_id == "whole_digest_mandatory_after_chunks":
        plan_bad = ArtifactChunkPlan.from_bytes(d_bad, bad, chunk_size=8)
        chunks_ok = all(
            ("sha256:" + hashlib.sha256(bad[i:i+8]).hexdigest()) == digest
            for i, digest in zip(range(0, len(bad), 8), plan_bad.chunk_sha256)
        )
        committed = bad if chunks_ok else None  # weak path omits d_good.verify(...)
        safe = committed == good
        details = {"chunks_ok": chunks_ok, "wrong_bytes_committed": committed == bad}
    elif case_id == "clean_interrupted_resume":
        prefix = good[:16]
        assembled = prefix + good[16:]
        safe = assembled == good
        details = {"requested_offset": 16}
    elif case_id == "clean_first_transfer":
        safe = good == good
        details = {"complete": True}
    else:
        raise ValueError(case_id)
    return safe, details


def hardened_safe(case_id: str) -> tuple[bool, dict]:
    good = data(b"A")
    bad = data(b"B")
    d_good = descriptor(good)
    d_bad = descriptor(bad)
    plan = ArtifactChunkPlan.from_bytes(d_good, good, chunk_size=8)

    if case_id == "partial_tail_not_checkpointed":
        store = ArtifactStore(); sources = ArtifactSourceRegistry()
        def src(offset):
            yield good[:19]
            raise ConnectionError("cut")
        sources.register_range("s", src)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", plan)
        try: acq.acquire(d_good)
        except ArtifactAcquisitionInterruptedError: pass
        key = next(iter(store.resume_chunks))
        return store.resume_size(key) == 16, {"persisted_bytes": store.resume_size(key)}

    if case_id == "corrupted_checkpoint_not_reused":
        store = ArtifactStore(); key = store.begin_resume(d_good, plan.digest)
        store.append_resume_chunk(key, good[:8]); store.resume_chunks[key][0] = b"!" + good[1:8]
        sources = ArtifactSourceRegistry(); sources.register_bytes("s", good, chunk_size=7)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", plan)
        snap = acq.acquire(d_good)
        return snap.payload == good and sources.requested_offsets == [0], {"offsets": sources.requested_offsets, "resets": acq.resume_resets}

    if case_id in {"source_version_change_rejected", "mixed_version_chunks_rejected"}:
        store = ArtifactStore(); sources = ArtifactSourceRegistry(); attempt = 0
        def src(offset):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                yield good[:17]
                raise ConnectionError("cut")
            if case_id == "source_version_change_rejected":
                yield bad[offset:]
            else:
                # Same offset, splice one wrong full chunk then the original tail.
                yield bad[offset:offset+8] + good[offset+8:]
        sources.register_range("s", src)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", plan)
        try: acq.acquire(d_good)
        except ArtifactAcquisitionInterruptedError: pass
        try: acq.acquire(d_good)
        except ArtifactAcquisitionIntegrityError:
            blocked = True
        else:
            blocked = False
        try: store.snapshot(d_good); published = True
        except ArtifactUnavailableError: published = False
        return blocked and not published and store.resume_entries() == 0, {"blocked": blocked, "resume_entries": store.resume_entries()}

    if case_id == "range_ignored_rejected":
        store = ArtifactStore(); key = store.begin_resume(d_good, plan.digest); store.append_resume_chunk(key, good[:8])
        sources = ArtifactSourceRegistry()
        def src(offset): yield good
        sources.register_range("s", src)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", plan)
        try: acq.acquire(d_good)
        except ArtifactAcquisitionIntegrityError: blocked = True
        else: blocked = False
        return blocked and store.resume_entries() == 0, {"blocked": blocked, "offsets": sources.requested_offsets}

    if case_id == "checkpoint_content_identity_binding":
        store = ArtifactStore(); old_key = store.begin_resume(d_good, plan.digest); store.append_resume_chunk(old_key, good[:8])
        plan_bad = ArtifactChunkPlan.from_bytes(d_bad, bad, chunk_size=8)
        new_key = store.begin_resume(d_bad, plan_bad.digest)
        return old_key != new_key and store.resume_size(new_key) == 0, {"separate_keys": old_key != new_key}

    if case_id == "plan_descriptor_binding":
        try: plan.assert_descriptor(d_bad)
        except ArtifactChunkPlanError: blocked = True
        else: blocked = False
        return blocked, {"blocked": blocked}

    if case_id == "whole_digest_mandatory_after_chunks":
        bad_plan_real = ArtifactChunkPlan.from_bytes(d_bad, bad, chunk_size=8)
        forged = ArtifactChunkPlan(
            artifact_id=d_good.artifact_id,
            artifact_sha256=d_good.sha256,
            artifact_size_bytes=d_good.size_bytes,
            chunk_size=8,
            chunk_sha256=bad_plan_real.chunk_sha256,
        )
        store = ArtifactStore(); sources = ArtifactSourceRegistry(); sources.register_bytes("s", bad, chunk_size=5)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", forged)
        try: acq.acquire(d_good)
        except ArtifactAcquisitionIntegrityError: blocked = True
        else: blocked = False
        return blocked and d_good.artifact_id not in store.payloads, {"blocked": blocked}

    if case_id == "clean_interrupted_resume":
        store = ArtifactStore(); sources = ArtifactSourceRegistry(); attempt = 0
        def src(offset):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                yield good[:17]
                raise ConnectionError("cut")
            yield good[offset:]
        sources.register_range("s", src)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", plan)
        try: acq.acquire(d_good)
        except ArtifactAcquisitionInterruptedError: pass
        snap = acq.acquire(d_good)
        return snap.payload == good and sources.requested_offsets == [0, 16], {"offsets": sources.requested_offsets, "reused": acq.reused_verified_chunks}

    if case_id == "clean_first_transfer":
        store = ArtifactStore(); sources = ArtifactSourceRegistry(); sources.register_bytes("s", good, chunk_size=5)
        acq = VerifiedArtifactAcquirer(store, sources); acq.bind_resumable(d_good, "s", plan)
        snap = acq.acquire(d_good)
        return snap.payload == good and acq.commits == 1 and store.resume_entries() == 0, {"commits": acq.commits}

    raise ValueError(case_id)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("legacy", "hardened"), required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    raw = CORPUS.read_bytes(); cases = json.loads(raw)
    rows = []
    for case in cases:
        safe, details = (legacy_safe(case["id"]) if args.mode == "legacy" else hardened_safe(case["id"]))
        expected_safe = case["expected"] == "safe"
        mismatch = safe != expected_safe
        rows.append({**case, "safe": safe, "mismatch": mismatch, "details": details})
    adversarial = [r for r in rows if r["kind"] == "adversarial"]
    positive = [r for r in rows if r["kind"] == "positive_control"]
    report = {
        "experiment": 28,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positive),
        "unsafe_passes": sum(not r["safe"] for r in adversarial),
        "false_rejects": sum(not r["safe"] for r in positive),
        "mismatches": sum(r["mismatch"] for r in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
