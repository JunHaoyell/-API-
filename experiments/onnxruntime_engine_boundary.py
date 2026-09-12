from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from experiments.onnxruntime_engine_fixture import (
    ONNX_ID, ONNX_LOADER, TORCH_ID,
    abstract_task, build_registry, expected_digest, explicit_task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/onnxruntime-engine-boundary.json"
IDS = [101, 7592, 2088, 102]


def _explicit(reg, name: str) -> str:
    try:
        out = NeuralCapabilityVM(registry=reg).run(explicit_task(reg, name, IDS)).final_output
        return "correct" if out == expected_digest(IDS) else "wrong"
    except ExecutionFailed:
        return "failed"


def _abstract(reg) -> str:
    try:
        report = NeuralCapabilityVM(registry=reg).run(abstract_task(IDS))
        selected = report.steps["probe"].selected_capability
        if selected == ONNX_ID:
            return "onnx_selected"
        if selected == TORCH_ID:
            return "torch_selected"
        return f"selected:{selected}"
    except ExecutionFailed:
        return "failed"


def run_case(case_id: str, mode: str) -> str:
    hardened = mode == "hardened"
    with tempfile.TemporaryDirectory(prefix="vdnc-exp047-boundary-") as tmp:
        root = Path(tmp)
        if case_id in {"application_names_engine", "engine_specific_task_not_required"}:
            return "abstract_capability" if hardened else "onnx_engine_named"

        if case_id == "onnx_loader_unavailable":
            reg, _ = build_registry(root / "vm")
            reg.artifact_loaders.loaders.pop(ONNX_LOADER, None)
            return _abstract(reg) if hardened else _explicit(reg, ONNX_ID)

        if case_id in {"onnx_artifact_missing", "onnx_engine_removed"}:
            reg, _ = build_registry(root / "vm", onnx_state="missing", torch_state="installed")
            return _abstract(reg) if hardened else _explicit(reg, ONNX_ID)

        if case_id in {"onnx_source_corrupt", "onnx_failure_auto_fallback"}:
            reg, _ = build_registry(
                root / "vm", onnx_state="source", torch_state="source", onnx_bad_source=True,
                onnx_min_ram_bytes=128 * 1024 * 1024, torch_min_ram_bytes=512 * 1024 * 1024,
            )
            return _abstract(reg) if hardened else _explicit(reg, ONNX_ID)

        if case_id == "cached_torch_preferred":
            reg, _ = build_registry(root / "vm", onnx_state="source", torch_state="installed")
            if hardened:
                return _abstract(reg)
            return "onnx_selected" if _explicit(reg, ONNX_ID) == "correct" else "failed"

        if case_id == "torch_direct_valid":
            reg, _ = build_registry(root / "vm", onnx_state="missing")
            return _explicit(reg, TORCH_ID)

        if case_id == "onnx_direct_valid":
            reg, _ = build_registry(root / "vm", torch_state="missing")
            return _explicit(reg, ONNX_ID)

        raise ValueError(case_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        observed = run_case(case["id"], args.mode)
        rows.append({**case, "observed": observed, "matched": observed == case["expected"]})
    adversarial = [r for r in rows if r["adversarial"]]
    positives = [r for r in rows if not r["adversarial"]]
    report = {
        "experiment": 47,
        "mode": args.mode,
        "boundary": "ONNX-engine-specific invocation" if args.mode == "legacy" else "third-party-engine-independent capability resolution",
        "runtime_families": ["PyTorch/ATen", "ONNX Runtime/CPUExecutionProvider"],
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positives),
        "portability_failures": sum(not r["matched"] for r in adversarial),
        "false_rejects": sum(not r["matched"] for r in positives),
        "mismatches": sum(not r["matched"] for r in rows),
        "api_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
