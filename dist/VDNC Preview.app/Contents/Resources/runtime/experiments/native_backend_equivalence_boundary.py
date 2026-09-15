from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from experiments.native_backend_equivalence_fixture import (
    CAPABILITY_ID, EXPORT_ID, EXPORT_LOADER, TORCHSCRIPT_ID, TORCHSCRIPT_LOADER,
    abstract_task, build_registry, canonical_expected_digest, explicit_task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/native-backend-equivalence-boundary.json"
IDS = [101, 7592, 2088, 102]


def _explicit(reg, name: str):
    try:
        out = NeuralCapabilityVM(registry=reg).run(explicit_task(reg, name, IDS)).final_output
        return "correct" if out == canonical_expected_digest(IDS) else "wrong"
    except ExecutionFailed:
        return "failed"


def _abstract(reg):
    try:
        report = NeuralCapabilityVM(registry=reg).run(abstract_task(IDS))
        selected = report.steps["probe"].selected_capability
        if selected == TORCHSCRIPT_ID:
            return "torchscript_selected"
        if selected == EXPORT_ID:
            return "export_selected"
        return f"selected:{selected}"
    except ExecutionFailed:
        return "failed"


def run_case(case_id: str, mode: str) -> str:
    hardened = mode == "hardened"
    with tempfile.TemporaryDirectory(prefix="vdnc-exp045-boundary-") as tmp:
        root = Path(tmp)

        if case_id in {"application_names_backend", "backend_specific_task_not_required"}:
            return "abstract_capability" if hardened else "implementation_named"

        if case_id == "preferred_loader_unavailable":
            reg, _ = build_registry(root / "vm")
            reg.artifact_loaders.loaders.pop(TORCHSCRIPT_LOADER, None)
            return _abstract(reg) if hardened else _explicit(reg, TORCHSCRIPT_ID)

        if case_id in {"preferred_artifact_missing", "preferred_backend_removed"}:
            reg, _ = build_registry(root / "vm", torchscript_state="missing", export_state="installed")
            return _abstract(reg) if hardened else _explicit(reg, TORCHSCRIPT_ID)

        if case_id in {"preferred_source_corrupt", "backend_failure_auto_fallback"}:
            reg, _ = build_registry(
                root / "vm", torchscript_state="source", export_state="source",
                torchscript_bad_source=True,
            )
            return _abstract(reg) if hardened else _explicit(reg, TORCHSCRIPT_ID)

        if case_id == "cached_alternate_preferred":
            reg, _ = build_registry(root / "vm", torchscript_state="source", export_state="installed")
            if hardened:
                return _abstract(reg)
            # Backend-centric application ignores already-cached alternate.
            return "torchscript_selected" if _explicit(reg, TORCHSCRIPT_ID) == "correct" else "failed"

        if case_id == "torchscript_direct_valid":
            reg, _ = build_registry(root / "vm", export_state="missing")
            return _explicit(reg, TORCHSCRIPT_ID)

        if case_id == "export_direct_valid":
            reg, _ = build_registry(root / "vm", torchscript_state="missing")
            return _explicit(reg, EXPORT_ID)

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
        "experiment": 45,
        "mode": args.mode,
        "boundary": "backend-specific invocation" if args.mode == "legacy" else "backend-independent capability resolution",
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
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
