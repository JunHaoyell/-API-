from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import tempfile
import threading
from pathlib import Path

from experiments.native_runtime_fixture import build_registry, expected_digest, task
from vdnc_vm.platform_sandbox import detect_platform_sandbox
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/native-runtime-sandbox-enforcement.json"
IDS_A = [101, 7592, 2088, 102]
IDS_B = [101, 2023, 2003, 102]


def _vm_call(reg, name, ids=IDS_A, *, instruction: str = ""):
    return NeuralCapabilityVM(registry=reg).run(task(reg, name, list(ids), instruction=instruction)).final_output


def _deny(callable_):
    try:
        callable_()
        return False
    except ExecutionFailed as exc:
        return "native_sandbox_denied:" in str(exc)


def run_case(cid: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp044-enf-") as tmp:
        root = Path(tmp)
        reg, name, impl, desc, payload = build_registry(root / "vm", hardened=True)

        if cid == "sandboxed_native_inference":
            output = _vm_call(reg, name)
            metrics = reg.last_isolated_worker_results[name]
            ok = (
                output == expected_digest(IDS_A)
                and metrics["native_inference_calls"] == 1
                and metrics["platform_sandbox_backend"] != "none"
            )
            return {"observed": "native_inference" if ok else "wrong", **metrics}

        if cid == "distinct_inputs":
            out_a = _vm_call(reg, name, IDS_A)
            out_b = _vm_call(reg, name, IDS_B)
            return {"observed": "distinct" if out_a != out_b else "same", "output_a": out_a, "output_b": out_b}

        if cid == "zero_copy_handoff":
            before = reg.isolated_worker_executor.copied_artifact_bytes
            _vm_call(reg, name)
            delta = reg.isolated_worker_executor.copied_artifact_bytes - before
            return {"observed": "zero_copy" if delta == 0 else "copied", "copied_artifact_bytes": delta}

        if cid == "warm_attestation_zero_rehash":
            _vm_call(reg, name)
            _vm_call(reg, name)
            metrics = reg.last_isolated_worker_results[name]
            return {
                "observed": "zero_rehash" if metrics["artifact_rehash_bytes"] == 0 else "rehash",
                "worker_rehash_bytes": metrics["artifact_rehash_bytes"],
            }

        if cid == "native_host_read_denied":
            secret = root / "secret.txt"; secret.write_text("secret", encoding="utf-8")
            return {"observed": "os_denied" if _deny(lambda: _vm_call(reg, name, instruction="native-probe:read:" + str(secret))) else "allowed"}

        if cid == "native_host_write_denied":
            target = root / "write.txt"
            denied = _deny(lambda: _vm_call(reg, name, instruction="native-probe:write:" + str(target)))
            return {"observed": "os_denied" if denied and not target.exists() else "allowed"}

        if cid == "native_model_mutation_denied":
            denied = _deny(lambda: _vm_call(reg, name, instruction="native-probe:mutate-model"))
            # Parent still verifies the same committed bytes afterwards.
            intact = reg.artifacts.attested_file_snapshot(desc).descriptor.sha256 == desc.sha256
            return {"observed": "os_denied" if denied and intact else "allowed", "artifact_intact": intact}

        if cid == "native_network_denied":
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", 0)); server.listen(1); server.settimeout(1.0)
            port = server.getsockname()[1]; accepted = []
            def accept_one():
                try:
                    conn, _ = server.accept(); accepted.append(True); conn.close()
                except OSError:
                    pass
            thread = threading.Thread(target=accept_one, daemon=True); thread.start()
            try:
                denied = _deny(lambda: _vm_call(reg, name, instruction=f"native-probe:network:127.0.0.1:{port}"))
            finally:
                server.close(); thread.join(timeout=1)
            return {"observed": "os_denied" if denied and not accepted else "allowed", "host_connection_accepted": bool(accepted)}

        if cid == "native_exec_denied":
            return {"observed": "os_denied" if _deny(lambda: _vm_call(reg, name, instruction="native-probe:exec")) else "allowed"}

        if cid == "native_scratch_allowed":
            output = _vm_call(reg, name, instruction="native-probe:scratch")
            return {"observed": "completed" if output == expected_digest(IDS_A) else "wrong"}

        if cid == "host_survives_denial":
            secret = root / "secret.txt"; secret.write_text("secret", encoding="utf-8")
            denied = _deny(lambda: _vm_call(reg, name, instruction="native-probe:read:" + str(secret)))
            output = _vm_call(reg, name)
            return {
                "observed": "host_survived" if denied and output == expected_digest(IDS_A) else "wrong",
                "worker_starts": reg.isolated_worker_executor.starts,
            }

        if cid == "tampered_model_denied_before_worker":
            snap = reg.artifacts.attested_file_snapshot(desc)
            path = Path(snap.path)
            with open(path, "r+b") as fh:
                first = fh.read(1); fh.seek(0); fh.write(bytes([first[0] ^ 1])); fh.flush(); os.fsync(fh.fileno())
            before = reg.isolated_worker_executor.starts
            try:
                _vm_call(reg, name)
                observed = "allowed"
            except ExecutionFailed as exc:
                observed = "integrity_denied" if "artifact" in str(exc).lower() else f"failed:{exc}"
            return {"observed": observed, "worker_start_delta": reg.isolated_worker_executor.starts - before}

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
    denial_ids = {
        "native_host_read_denied", "native_host_write_denied", "native_model_mutation_denied",
        "native_network_denied", "native_exec_denied",
    }
    report = {
        "experiment": 44,
        "runtime": "PyTorch TorchScript / LibTorch CPU",
        "platform_sandbox_backend": info.backend,
        "kernel_enforced": info.kernel_enforced,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "native_inference_passed": sum(r["passed"] for r in rows if r["id"] in {"sandboxed_native_inference", "distinct_inputs"}),
        "native_os_denial_cases": len(denial_ids),
        "native_os_denials_passed": sum(r["passed"] for r in rows if r["id"] in denial_ids),
        "zero_copy_passed": sum(r["passed"] for r in rows if r["id"] == "zero_copy_handoff"),
        "attested_warm_start_passed": sum(r["passed"] for r in rows if r["id"] == "warm_attestation_zero_rehash"),
        "host_survival_passed": sum(r["passed"] for r in rows if r["id"] == "host_survives_denial"),
        "tamper_preworker_passed": sum(r["passed"] for r in rows if r["id"] == "tampered_model_denied_before_worker"),
        "api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
