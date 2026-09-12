from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import tempfile
import threading
from pathlib import Path

from experiments.platform_sandbox_fixture import (
    add_hardened_candidate,
    budget,
    build_hardened_registry,
    direct_step,
    explicit_task,
    payload,
)
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactIntegrityError
from vdnc_vm.isolated_workers import IsolatedWorkerError, IsolatedWorkerExecutor
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.platform_sandbox import detect_platform_sandbox
from vdnc_vm.runtime import NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/platform-sandbox-attestation-enforcement.json"
LOADER = "vdnc.mmap-io-probe/v1"


def direct_env(root: Path, tag: str, *, size: int = 2 * 1024 * 1024):
    store = PersistentArtifactStore(root / "cache", enable_cache_attestation=True)
    data = payload(tag, size_bytes=size)
    desc = ArtifactDescriptor.from_bytes(
        f"artifact:exp043:{tag}", data, role="model", media_type="application/octet-stream"
    )
    store.install(desc, data)
    return store, desc, data


def run_case(cid: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp043-enf-") as tmp:
        root = Path(tmp)
        if cid == "full_vm_native_attested":
            reg = build_hardened_registry(root / "vm")
            _, desc, _, _ = add_hardened_candidate(
                reg, "impl.native", artifact_payload=payload("full-vm-native", size_bytes=4 * 1024 * 1024)
            )
            report = NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.native"))
            metrics = reg.last_isolated_worker_results["impl.native"]
            att = reg.artifacts.cache_attestations
            ok = (
                report.final_output == desc.sha256
                and metrics["artifact_rehash_bytes"] == 0
                and metrics["platform_sandbox_backend"] != "none"
                and att.full_hash_verifications == 1
            )
            return {
                "observed": "completed" if ok else "wrong",
                "backend": metrics["platform_sandbox_backend"],
                "host_full_hash_bytes": att.full_hash_bytes,
                "worker_rehash_bytes": metrics["artifact_rehash_bytes"],
            }

        store, desc, data = direct_env(root, cid)
        snap = store.attested_file_snapshot(desc)
        executor = IsolatedWorkerExecutor()
        secret = root / "secret.txt"; secret.write_text("secret", encoding="utf-8")
        write_target = root / "write.txt"

        if cid in {"native_read_denied", "native_write_denied", "native_artifact_mutation_denied", "native_exec_denied", "native_scratch_allowed"}:
            action, target = {
                "native_read_denied": ("native_read_path", str(secret)),
                "native_write_denied": ("native_write_path", str(write_target)),
                "native_artifact_mutation_denied": ("native_write_path", str(snap.path)),
                "native_exec_denied": ("native_exec", None),
                "native_scratch_allowed": ("native_scratch", None),
            }[cid]
            try:
                result = executor.execute(
                    LOADER, (snap,), direct_step(action, target), {}, [], budget(),
                    confine_io=True, native_sandbox=True,
                )
                return {
                    "observed": "completed" if cid == "native_scratch_allowed" and str(result.output).startswith("sha256:") else "allowed",
                    "backend": result.platform_sandbox_backend,
                }
            except IsolatedWorkerError as exc:
                return {"observed": "os_denied" if exc.status == "isolated_worker_os_sandbox_denied" else f"failed:{exc.status}", "status": exc.status}

        if cid == "native_network_denied":
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", 0)); server.listen(1); server.settimeout(1.0)
            port = server.getsockname()[1]; accepted = []
            def waiter():
                try:
                    conn, _ = server.accept(); accepted.append(True); conn.close()
                except OSError:
                    pass
            thread = threading.Thread(target=waiter, daemon=True); thread.start()
            try:
                executor.execute(
                    LOADER, (snap,), direct_step("native_network", f"127.0.0.1:{port}"), {}, [], budget(),
                    confine_io=True, native_sandbox=True,
                )
                observed = "allowed"
            except IsolatedWorkerError as exc:
                observed = "os_denied" if exc.status == "isolated_worker_os_sandbox_denied" else f"failed:{exc.status}"
            finally:
                server.close(); thread.join(timeout=1)
            return {"observed": observed, "host_connection_accepted": bool(accepted)}

        if cid == "warm_host_attestation_hit":
            att = store.cache_attestations
            before = att.full_hash_verifications
            store.attested_file_snapshot(desc)
            return {
                "observed": "attestation_hit" if att.full_hash_verifications == before else "rehashed",
                "full_hash_verifications": att.full_hash_verifications,
                "attestation_hits": att.attestation_hits,
            }

        if cid == "worker_rehash_elided":
            result = executor.execute(
                LOADER, (snap,), direct_step("digest"), {}, [], budget(),
                confine_io=True, native_sandbox=True,
            )
            return {
                "observed": "zero_rehash" if result.artifact_rehash_bytes == 0 else "rehash",
                "worker_rehash_bytes": result.artifact_rehash_bytes,
            }

        if cid == "forged_mac_forces_rehash":
            att = store.cache_attestations
            record = att.record_path(desc.artifact_id, desc.sha256, desc.size_bytes)
            value = json.loads(record.read_text("utf-8")); value["mac_sha256"] = "hmac-sha256:" + "f" * 64
            record.write_text(json.dumps(value), encoding="utf-8")
            before = att.full_hash_verifications
            store.attested_file_snapshot(desc)
            return {
                "observed": "rehashed" if att.full_hash_verifications == before + 1 else "attestation_hit",
                "invalid_attestations": att.invalid_attestations,
            }

        if cid == "tampered_content_denied":
            path = Path(snap.path)
            with open(path, "r+b") as fh:
                first = fh.read(1); fh.seek(0); fh.write(bytes([first[0] ^ 1])); fh.flush(); os.fsync(fh.fileno())
            try:
                store.attested_file_snapshot(desc)
                return {"observed": "allowed"}
            except ArtifactIntegrityError:
                return {"observed": "integrity_denied", "full_hash_verifications": store.cache_attestations.full_hash_verifications}

        if cid == "host_survives_os_denial":
            try:
                executor.execute(
                    LOADER, (snap,), direct_step("native_read_path", str(secret)), {}, [], budget(),
                    confine_io=True, native_sandbox=True,
                )
            except IsolatedWorkerError as exc:
                if exc.status != "isolated_worker_os_sandbox_denied":
                    return {"observed": f"failed:{exc.status}"}
            result = executor.execute(
                LOADER, (snap,), direct_step("digest"), {}, [], budget(),
                confine_io=True, native_sandbox=True,
            )
            return {"observed": "host_survived" if result.output == desc.sha256 else "wrong", "worker_starts": executor.starts}

        raise ValueError(cid)


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--output", required=True); args = ap.parse_args()
    info = detect_platform_sandbox()
    if not info.available:
        raise SystemExit(f"native platform sandbox unavailable: {info.detail}")
    raw = CORPUS.read_bytes(); rows = []
    for case in json.loads(raw):
        observed = run_case(case["id"])
        rows.append({**case, **observed, "passed": observed["observed"] == case["expected"]})
    native_ids = {"native_read_denied","native_write_denied","native_artifact_mutation_denied","native_network_denied","native_exec_denied"}
    attestation_ids = {"warm_host_attestation_hit","worker_rehash_elided","forged_mac_forces_rehash","tampered_content_denied"}
    report = {
        "experiment": 43,
        "platform_sandbox_backend": info.backend,
        "kernel_enforced": info.kernel_enforced,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "native_os_denial_cases": len(native_ids),
        "native_os_denials_passed": sum(r["passed"] for r in rows if r["id"] in native_ids),
        "attestation_cases": len(attestation_ids),
        "attestation_cases_passed": sum(r["passed"] for r in rows if r["id"] in attestation_ids),
        "full_vm_passed": sum(r["passed"] for r in rows if r["id"] == "full_vm_native_attested"),
        "scratch_positive_passed": sum(r["passed"] for r in rows if r["id"] == "native_scratch_allowed"),
        "host_survival_passed": sum(r["passed"] for r in rows if r["id"] == "host_survives_os_denial"),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
