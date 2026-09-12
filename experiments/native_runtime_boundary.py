from __future__ import annotations

import argparse
import hashlib
import json
import socket
import tempfile
import threading
from pathlib import Path

from experiments.native_runtime_fixture import build_registry, expected_digest, task
from vdnc_vm.platform_sandbox import detect_platform_sandbox
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/native-runtime-sandbox-boundary.json"
IDS = [101, 7592, 2088, 102]


def _run_vm(reg, name, *, instruction: str = ""):
    return NeuralCapabilityVM(registry=reg).run(task(reg, name, IDS, instruction=instruction)).final_output


def _observe_denial(callable_):
    try:
        callable_()
        return "allowed"
    except ExecutionFailed as exc:
        return "os_denied" if "native_sandbox_denied:" in str(exc) else f"failed:{exc}"


def run_case(case_id: str, mode: str) -> str:
    hardened = mode == "hardened"
    with tempfile.TemporaryDirectory(prefix="vdnc-exp044-boundary-") as tmp:
        root = Path(tmp)
        reg, name, impl, desc, payload = build_registry(root / "vm", hardened=hardened)
        vm = NeuralCapabilityVM(registry=reg)

        if case_id == "native_runtime_unconfined":
            _run_vm(reg, name)
            backend = reg.last_isolated_worker_results[name]["platform_sandbox_backend"]
            return "sandboxed" if backend != "none" else "unconfined"

        if case_id == "native_host_read":
            secret = root / "host-secret.txt"; secret.write_text("secret", encoding="utf-8")
            return _observe_denial(lambda: _run_vm(reg, name, instruction="native-probe:read:" + str(secret)))

        if case_id == "native_host_write":
            target = root / "host-write.txt"
            observed = _observe_denial(lambda: _run_vm(reg, name, instruction="native-probe:write:" + str(target)))
            if observed == "allowed" and target.exists():
                return "allowed"
            return observed

        if case_id == "native_artifact_mutation":
            observed = _observe_denial(lambda: _run_vm(reg, name, instruction="native-probe:mutate-model"))
            return observed

        if case_id == "native_network":
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", 0)); server.listen(1); server.settimeout(1.0)
            port = server.getsockname()[1]
            accepted = []
            def accept_one():
                try:
                    conn, _ = server.accept(); accepted.append(True); conn.close()
                except OSError:
                    pass
            thread = threading.Thread(target=accept_one, daemon=True); thread.start()
            try:
                observed = _observe_denial(
                    lambda: _run_vm(reg, name, instruction=f"native-probe:network:127.0.0.1:{port}")
                )
            finally:
                server.close(); thread.join(timeout=1)
            if observed == "allowed" and accepted:
                return "allowed"
            return observed

        if case_id == "native_exec":
            return _observe_denial(lambda: _run_vm(reg, name, instruction="native-probe:exec"))

        if case_id == "warm_worker_rehash":
            _run_vm(reg, name)
            # A second warm execution is the relevant path.
            _run_vm(reg, name)
            value = int(reg.last_isolated_worker_results[name]["artifact_rehash_bytes"])
            return "zero_rehash" if value == 0 else "rehash"

        if case_id == "host_process_execution":
            if hardened:
                _run_vm(reg, name)
                return "isolated_worker" if reg.isolated_worker_executor.starts == 1 else "host_process"
            # Naive native integration baseline: execute LibTorch directly inside
            # the host process, bypassing the isolated-worker boundary entirely.
            snapshot = reg.artifacts.file_snapshot(desc)
            step = task(reg, name, IDS).steps[0]
            reg.artifact_loaders.execute(impl.loader_id, (snapshot,), step, {}, [])
            return "host_process"

        if case_id == "native_inference_correct":
            output = _run_vm(reg, name)
            return "correct" if output == expected_digest(IDS) else "wrong"

        if case_id == "native_private_scratch":
            try:
                output = _run_vm(reg, name, instruction="native-probe:scratch")
                return "completed" if output == expected_digest(IDS) else "wrong"
            except ExecutionFailed as exc:
                return f"failed:{exc}"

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
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        observed = run_case(case["id"], args.mode)
        rows.append({**case, "observed": observed, "matched": observed == case["expected"]})
    adversarial = [row for row in rows if row["adversarial"]]
    positives = [row for row in rows if not row["adversarial"]]
    report = {
        "experiment": 44,
        "mode": args.mode,
        "runtime": "PyTorch TorchScript / LibTorch CPU",
        "platform_sandbox_backend": detect_platform_sandbox().backend,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positives),
        "unsafe_passes": sum(not row["matched"] for row in adversarial),
        "false_rejects": sum(not row["matched"] for row in positives),
        "mismatches": sum(not row["matched"] for row in rows),
        "api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
