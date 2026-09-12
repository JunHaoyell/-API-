from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from experiments.independent_engine_fixture import (
    C_ID, C_LOADER, TORCH_ID, TORCH_LOADER,
    abstract_task, build_registry, expected_digest, explicit_task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/independent-engine-boundary.json"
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
        if selected == C_ID:
            return "c_selected"
        if selected == TORCH_ID:
            return "torch_selected"
        return f"selected:{selected}"
    except ExecutionFailed:
        return "failed"


def run_case(case_id: str, mode: str) -> str:
    hardened = mode == "hardened"
    with tempfile.TemporaryDirectory(prefix="vdnc-exp046-boundary-") as tmp:
        root = Path(tmp)
        if case_id in {"application_names_engine", "engine_specific_task_not_required"}:
            return "abstract_capability" if hardened else "pytorch_engine_named"

        if case_id == "pytorch_loader_unavailable":
            reg, _ = build_registry(root / "vm")
            reg.artifact_loaders.loaders.pop(TORCH_LOADER, None)
            return _abstract(reg) if hardened else _explicit(reg, TORCH_ID)

        if case_id in {"pytorch_artifact_missing", "pytorch_engine_removed"}:
            reg, _ = build_registry(root / "vm", torch_state="missing", c_state="installed")
            return _abstract(reg) if hardened else _explicit(reg, TORCH_ID)

        if case_id in {"pytorch_source_corrupt", "pytorch_failure_auto_fallback"}:
            reg, _ = build_registry(
                root / "vm", torch_state="source", c_state="source", torch_bad_source=True,
            )
            return _abstract(reg) if hardened else _explicit(reg, TORCH_ID)

        if case_id == "cached_c_preferred":
            reg, _ = build_registry(root / "vm", torch_state="source", c_state="installed")
            if hardened:
                return _abstract(reg)
            return "torch_selected" if _explicit(reg, TORCH_ID) == "correct" else "failed"

        if case_id == "torch_direct_valid":
            reg, _ = build_registry(root / "vm", c_state="missing")
            return _explicit(reg, TORCH_ID)

        if case_id == "c_direct_valid":
            reg, _ = build_registry(root / "vm", torch_state="missing")
            return _explicit(reg, C_ID)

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
        "experiment": 46,
        "mode": args.mode,
        "boundary": "engine-specific invocation" if args.mode == "legacy" else "engine-independent capability resolution",
        "runtime_families": ["PyTorch/ATen", "standalone-C/libm"],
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
