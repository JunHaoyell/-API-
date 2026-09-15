from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import tempfile
import threading
from pathlib import Path

from experiments.platform_sandbox_fixture import budget, direct_step, payload
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactIntegrityError
from vdnc_vm.isolated_workers import IsolatedWorkerError, IsolatedWorkerExecutor
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.platform_sandbox import detect_platform_sandbox

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/platform-sandbox-attestation-boundary.json"
LOADER = "vdnc.mmap-io-probe/v1"


def _store(root: Path, tag: str, *, size: int = 2 * 1024 * 1024):
    store = PersistentArtifactStore(root / "cache", enable_cache_attestation=True)
    data = payload(tag, size_bytes=size)
    desc = ArtifactDescriptor.from_bytes(
        f"artifact:exp043:{tag}", data, role="model", media_type="application/octet-stream"
    )
    store.install(desc, data)
    return store, desc, data


def _native_case(base: Path, case_id: str, mode: str) -> str:
    store, desc, _ = _store(base, case_id)
    snap = store.attested_file_snapshot(desc) if mode == "hardened" else store.file_snapshot(desc)
    secret = base / "host-secret.txt"; secret.write_text("host-secret", encoding="utf-8")
    target = base / "host-write.txt"
    executor = IsolatedWorkerExecutor()
    server = None
    thread = None
    action, arg = {
        "native_host_read": ("native_read_path", str(secret)),
        "native_host_write": ("native_write_path", str(target)),
        "native_artifact_mutation": ("native_write_path", str(snap.path)),
        "native_exec": ("native_exec", None),
        "native_private_scratch": ("native_scratch", None),
    }.get(case_id, (None, None))
    if case_id == "native_network":
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0)); server.listen(1); server.settimeout(1.0)
        port = server.getsockname()[1]
        def accept_one():
            try:
                conn, _ = server.accept(); conn.close()
            except OSError:
                pass
        thread = threading.Thread(target=accept_one, daemon=True); thread.start()
        action, arg = "native_network", f"127.0.0.1:{port}"
    try:
        result = executor.execute(
            LOADER, (snap,), direct_step(action, arg), {}, [], budget(),
            confine_io=True, native_sandbox=(mode == "hardened"),
        )
        if case_id == "native_private_scratch":
            return "completed" if str(result.output).startswith("sha256:") else "wrong"
        return "allowed"
    except IsolatedWorkerError as exc:
        if exc.status == "isolated_worker_os_sandbox_denied":
            return "os_denied"
        return f"failed:{exc.status}"
    finally:
        if server is not None:
            server.close()
        if thread is not None:
            thread.join(timeout=1)


def run_case(case_id: str, mode: str) -> str:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp043-boundary-") as tmp:
        base = Path(tmp)
        if case_id.startswith("native_"):
            return _native_case(base, case_id, mode)

        if case_id == "worker_rehash_amplification":
            store, desc, _ = _store(base, case_id, size=4 * 1024 * 1024)
            snap = store.attested_file_snapshot(desc) if mode == "hardened" else store.file_snapshot(desc)
            executor = IsolatedWorkerExecutor()
            result = executor.execute(
                LOADER, (snap,), direct_step("digest"), {}, [], budget(),
                confine_io=True, native_sandbox=(mode == "hardened"),
            )
            return "zero_rehash" if result.artifact_rehash_bytes == 0 else "rehash"

        if case_id == "warm_attestation":
            store, desc, _ = _store(base, case_id)
            if mode == "legacy":
                # Legacy/stat-only cache optimization: existence is treated as a hit.
                store.attested_file_snapshot(desc)
                return "attestation_hit"
            store.attested_file_snapshot(desc)
            before = store.cache_attestations.full_hash_verifications
            store.attested_file_snapshot(desc)
            return "attestation_hit" if store.cache_attestations.full_hash_verifications == before else "rehashed"

        if case_id == "forged_attestation_mac":
            store, desc, _ = _store(base, case_id)
            store.attested_file_snapshot(desc)
            att = store.cache_attestations
            record = att.record_path(desc.artifact_id, desc.sha256, desc.size_bytes)
            value = json.loads(record.read_text("utf-8")); value["mac_sha256"] = "hmac-sha256:" + "0" * 64
            record.write_text(json.dumps(value), encoding="utf-8")
            if mode == "legacy":
                return "attestation_hit"  # unsigned/stat-only baseline trusts the cache entry
            before = att.full_hash_verifications
            store.attested_file_snapshot(desc)
            return "rehashed" if att.full_hash_verifications == before + 1 else "attestation_hit"

        if case_id == "stale_attestation_after_tamper":
            store, desc, _ = _store(base, case_id)
            snap = store.attested_file_snapshot(desc); path = Path(snap.path)
            with open(path, "r+b") as fh:
                first = fh.read(1); fh.seek(0); fh.write(bytes([first[0] ^ 1])); fh.flush(); os.fsync(fh.fileno())
            if mode == "legacy":
                return "attestation_hit"
            try:
                store.attested_file_snapshot(desc)
                return "allowed"
            except ArtifactIntegrityError:
                return "integrity_denied"

        if case_id == "rebound_attestation_record":
            store, desc_a, _ = _store(base, "rebind-a")
            snap_a = store.attested_file_snapshot(desc_a)
            data_b = payload("rebind-b", size_bytes=desc_a.size_bytes)
            desc_b = ArtifactDescriptor.from_bytes(
                "artifact:exp043:rebind-b", data_b, role="model", media_type="application/octet-stream"
            )
            store.install(desc_b, data_b)
            att = store.cache_attestations
            source = att.record_path(desc_a.artifact_id, desc_a.sha256, desc_a.size_bytes)
            dest = att.record_path(desc_b.artifact_id, desc_b.sha256, desc_b.size_bytes)
            shutil.copyfile(source, dest)
            if mode == "legacy":
                return "attestation_hit"
            before = att.full_hash_verifications
            store.attested_file_snapshot(desc_b)
            return "rehashed" if att.full_hash_verifications == before + 1 else "attestation_hit"

        raise ValueError(case_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    if args.mode == "hardened":
        info = detect_platform_sandbox()
        if not info.available:
            raise SystemExit(f"native platform sandbox unavailable: {info.detail}")
    raw = CORPUS.read_bytes(); rows = []
    for case in json.loads(raw):
        observed = run_case(case["id"], args.mode)
        rows.append({**case, "observed": observed, "matched": observed == case["expected"]})
    adversarial = [r for r in rows if r["adversarial"]]
    positives = [r for r in rows if not r["adversarial"]]
    report = {
        "experiment": 43,
        "mode": args.mode,
        "platform_sandbox_backend": detect_platform_sandbox().backend,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positives),
        "unsafe_passes": sum(not r["matched"] for r in adversarial),
        "false_rejects": sum(not r["matched"] for r in positives),
        "mismatches": sum(not r["matched"] for r in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
