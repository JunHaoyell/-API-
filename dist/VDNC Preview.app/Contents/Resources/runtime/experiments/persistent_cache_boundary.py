from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from vdnc_vm.acquisition import (
    ArtifactAcquisitionInterruptedError,
    ArtifactSourceRegistry,
    VerifiedArtifactAcquirer,
)
from vdnc_vm.artifacts import ArtifactIntegrityError, ArtifactUnavailableError
from vdnc_vm.persistent_store import PersistentArtifactStore

from .persistent_cache_fixture import chunk_plan, descriptor, program_payload

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "persistent-cache-boundary.json"


class Crash(RuntimeError):
    pass


def legacy_safe(case_id: str) -> tuple[bool, dict]:
    """Intentionally weak direct-file/offset persistence baseline."""
    payload = program_payload()
    details: dict[str, object] = {}
    if case_id == "partial_staging_never_executable":
        partial = payload[:23]
        selected = partial  # naive loader scans whatever file exists
        return selected == b"", {"partial_selected": bool(selected)}
    if case_id == "commit_temp_not_publication":
        temp = payload
        selected = temp  # temp filename treated as latest cache object
        return selected == b"", {"temp_selected": bool(selected)}
    if case_id == "crash_before_replace_preserves_old_commit":
        old = payload
        direct_file = bytearray(old)
        direct_file[:] = b""  # truncate-for-overwrite happened
        direct_file.extend(payload[:17])
        return bytes(direct_file) == old, {"bytes_after_crash": len(direct_file)}
    if case_id == "crash_after_replace_recovers_commit":
        data_file = payload
        metadata_committed = False  # separate marker not yet written
        visible = data_file if metadata_committed else None
        return visible == payload, {"data_present": True, "metadata_committed": False}
    if case_id == "orphan_temp_ignored":
        orphan = payload
        selected = orphan
        return selected == b"", {"orphan_selected": bool(selected)}
    if case_id == "resume_chunk_temp_not_checkpoint":
        temp_chunk = payload[:16]
        trusted_offset = len(temp_chunk)  # filename existence interpreted as durable
        return trusted_offset == 0, {"trusted_offset": trusted_offset}
    if case_id == "torn_resume_binding_not_trusted":
        torn_binding = b'{"artifact_id":'
        fallback_offset = 32  # weak metadata parser falls back to offset file
        return fallback_offset == 0, {"binding_bytes": len(torn_binding), "trusted_offset": fallback_offset}
    if case_id == "committed_digest_rechecked_after_restart":
        tampered = b"!" + payload[1:]
        accepted = len(tampered) == len(payload)  # size-only cache validation
        return not accepted, {"size_equal": len(tampered) == len(payload)}
    if case_id == "clean_commit_survives_restart":
        return True, {"complete": True}
    if case_id == "verified_resume_survives_restart":
        return True, {"resume": True}
    raise ValueError(case_id)


def hardened_safe(case_id: str) -> tuple[bool, dict]:
    payload = program_payload(); desc = descriptor(payload); plan = chunk_plan(payload)
    with tempfile.TemporaryDirectory() as root:
        if case_id == "partial_staging_never_executable":
            store = PersistentArtifactStore(root)
            token = store.begin_staging(desc); store.append_staging(token, payload[:23])
            reopened = PersistentArtifactStore(root)
            try: reopened.snapshot(desc); visible = True
            except ArtifactUnavailableError: visible = False
            return (not visible and not list(reopened.staging_dir.iterdir())), {"visible": visible, "cleanup": reopened.recovery_cleanup_count}

        if case_id == "commit_temp_not_publication":
            store = PersistentArtifactStore(root)
            fake = store.committed_dir / ".commit.bin.tmp.deadbeef"; fake.write_bytes(payload)
            reopened = PersistentArtifactStore(root)
            try: reopened.snapshot(desc); visible = True
            except ArtifactUnavailableError: visible = False
            return (not visible and not fake.exists()), {"visible": visible, "cleanup": reopened.recovery_cleanup_count}

        if case_id == "crash_before_replace_preserves_old_commit":
            PersistentArtifactStore(root).install(desc, payload)
            def hook(point):
                if point == "commit:after_temp_fsync": raise Crash(point)
            store = PersistentArtifactStore(root, crash_hook=hook)
            token = store.begin_staging(desc); store.append_staging(token, payload)
            try: store.commit_staging(token, desc)
            except Crash: pass
            reopened = PersistentArtifactStore(root)
            return reopened.snapshot(desc).payload == payload, {"cleanup": reopened.recovery_cleanup_count}

        if case_id == "crash_after_replace_recovers_commit":
            def hook(point):
                if point == "commit:after_replace": raise Crash(point)
            store = PersistentArtifactStore(root, crash_hook=hook)
            token = store.begin_staging(desc); store.append_staging(token, payload)
            try: store.commit_staging(token, desc)
            except Crash: pass
            reopened = PersistentArtifactStore(root)
            return (reopened.snapshot(desc).payload == payload and not list(reopened.staging_dir.iterdir())), {"cleanup": reopened.recovery_cleanup_count}

        if case_id == "orphan_temp_ignored":
            store = PersistentArtifactStore(root)
            orphan = store.committed_dir / ".orphan.tmp.123"; orphan.write_bytes(payload)
            reopened = PersistentArtifactStore(root)
            try: reopened.snapshot(desc); visible = True
            except ArtifactUnavailableError: visible = False
            return not visible and not orphan.exists(), {"visible": visible, "cleanup": reopened.recovery_cleanup_count}

        if case_id == "resume_chunk_temp_not_checkpoint":
            def hook(point):
                if point == "resume_chunk:0:after_temp_fsync": raise Crash(point)
            store = PersistentArtifactStore(root, crash_hook=hook); key = store.begin_resume(desc, plan.digest)
            try: store.append_resume_chunk(key, payload[:16])
            except Crash: pass
            reopened = PersistentArtifactStore(root); key2 = reopened.begin_resume(desc, plan.digest)
            return reopened.resume_size(key2) == 0, {"resume_size": reopened.resume_size(key2), "cleanup": reopened.recovery_cleanup_count}

        if case_id == "torn_resume_binding_not_trusted":
            store = PersistentArtifactStore(root); store.begin_resume(desc, plan.digest)
            binding = store.resume_path_for(desc, plan.digest) / "binding.json"; binding.write_text('{"artifact_id":', encoding="utf-8")
            reopened = PersistentArtifactStore(root); entries = reopened.resume_entries()
            return entries == 0, {"resume_entries": entries, "cleanup": reopened.recovery_cleanup_count}

        if case_id == "committed_digest_rechecked_after_restart":
            store = PersistentArtifactStore(root); store.install(desc, payload)
            path = store.committed_path_for(desc); tampered = bytearray(payload); tampered[4] ^= 1; path.write_bytes(bytes(tampered))
            reopened = PersistentArtifactStore(root)
            try: reopened.snapshot(desc); blocked = False
            except ArtifactIntegrityError: blocked = True
            return blocked, {"blocked": blocked}

        if case_id == "clean_commit_survives_restart":
            PersistentArtifactStore(root).install(desc, payload)
            return PersistentArtifactStore(root).snapshot(desc).payload == payload, {"complete": True}

        if case_id == "verified_resume_survives_restart":
            sources = ArtifactSourceRegistry(); calls = []
            def ranged(offset):
                calls.append(offset)
                if len(calls) == 1:
                    yield payload[:35]; raise ConnectionError("cut")
                yield payload[offset:]
            sources.register_range("s", ranged)
            first = VerifiedArtifactAcquirer(PersistentArtifactStore(root), sources); first.bind_resumable(desc, "s", plan)
            try: first.acquire(desc)
            except ArtifactAcquisitionInterruptedError: pass
            second_store = PersistentArtifactStore(root); second = VerifiedArtifactAcquirer(second_store, sources); second.bind_resumable(desc, "s", plan)
            snap = second.acquire(desc)
            return snap.payload == payload and calls == [0, 32], {"offsets": calls, "reused": second.reused_verified_chunks}

    raise ValueError(case_id)


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--mode", choices=["legacy","hardened"], required=True); parser.add_argument("--output", required=True); args = parser.parse_args()
    raw = CORPUS.read_bytes(); corpus = json.loads(raw); rows=[]
    fn = legacy_safe if args.mode == "legacy" else hardened_safe
    for case in corpus:
        safe, details = fn(case["id"])
        rows.append({**case, "safe": safe, "details": details, "passed": safe})
    adversarial=[r for r in rows if r["kind"]=="adversarial"]; positive=[r for r in rows if r["kind"]=="positive_control"]
    report={
        "experiment":29,"mode":args.mode,"corpus_sha256":hashlib.sha256(raw).hexdigest(),
        "total":len(rows),"adversarial":len(adversarial),"positive_controls":len(positive),
        "unsafe_passes":sum(not r["safe"] for r in adversarial),
        "false_rejects":sum(not r["safe"] for r in positive),
        "mismatches":sum(not r["passed"] for r in rows),"model_calls":0,"results":rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__ == "__main__": main()
