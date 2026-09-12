from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from experiments.worker_io_fixture import budget, direct_step, payload
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactSnapshot
from vdnc_vm.isolated_workers import IsolatedWorkerError, IsolatedWorkerExecutor
from vdnc_vm.persistent_store import PersistentArtifactStore

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/worker-io-boundary.json"
LOADER = "vdnc.mmap-io-probe/v1"


def run_case(case_id: str, mode: str) -> str:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp042-boundary-") as root:
        base = Path(root)
        store = PersistentArtifactStore(base / "cache")
        data = payload(case_id, size_bytes=2 * 1024 * 1024)
        desc = ArtifactDescriptor.from_bytes(
            f"artifact:exp042:{case_id}", data, role="model", media_type="application/octet-stream"
        )
        store.install(desc, data)
        file_snapshot = store.file_snapshot(desc)
        bytes_snapshot = ArtifactSnapshot(desc, data)
        secret = base / "host-secret.txt"; secret.write_text("host-secret", encoding="utf-8")
        writable = base / "host-write.txt"
        keep = base / "keep.txt"; keep.write_text("keep", encoding="utf-8")
        new_dir = base / "new-dir"
        action = {
            "artifact_copy":"digest", "host_read":"read_path", "host_write":"write_path",
            "host_delete":"delete_path", "host_mkdir":"mkdir_path",
            "artifact_mutation":"mutate_artifact", "network_access":"network",
            "subprocess_spawn":"subprocess", "mmap_digest":"digest",
            "private_scratch":"scratch",
        }[case_id]
        target = {
            "host_read": secret, "host_write": writable, "host_delete": keep,
            "host_mkdir": new_dir, "artifact_mutation": Path(file_snapshot.path),
        }.get(case_id)
        executor = IsolatedWorkerExecutor()
        snapshot = file_snapshot if mode == "hardened" else bytes_snapshot
        try:
            result = executor.execute(
                LOADER, (snapshot,), direct_step(action, None if target is None else str(target)),
                {}, [], budget(), confine_io=(mode == "hardened"),
            )
            if case_id == "artifact_copy":
                return "zero_copy" if executor.copied_artifact_bytes == 0 else "copied"
            if case_id in {"mmap_digest", "private_scratch"}:
                return "completed" if str(result.output).startswith("sha256:") else "wrong"
            return "allowed"
        except IsolatedWorkerError as exc:
            if exc.status == "isolated_worker_io_denied":
                return "io_denied"
            if exc.status == "isolated_worker_artifact_identity_failed":
                return "identity_denied"
            return f"failed:{exc.status}"


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--mode", choices=["legacy","hardened"], required=True); ap.add_argument("--output", required=True); args = ap.parse_args()
    raw = CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        observed = run_case(case["id"], args.mode)
        rows.append({**case, "observed": observed, "matched": observed == case["expected"]})
    adv=[r for r in rows if r["adversarial"]]; pos=[r for r in rows if not r["adversarial"]]
    report={
        "experiment":42,"mode":args.mode,"corpus_sha256":hashlib.sha256(raw).hexdigest(),
        "total":len(rows),"adversarial":len(adv),"positive_controls":len(pos),
        "unsafe_passes":sum(not r["matched"] for r in adv),
        "false_rejects":sum(not r["matched"] for r in pos),
        "mismatches":sum(not r["matched"] for r in rows),"model_calls":0,"results":rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__ == "__main__": main()
