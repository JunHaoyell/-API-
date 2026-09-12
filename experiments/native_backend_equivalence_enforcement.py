from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from experiments.native_backend_equivalence_fixture import (
    EXPORT_ID, TORCHSCRIPT_ID, TORCHSCRIPT_LOADER,
    abstract_task, build_registry, canonical_expected_digest, explicit_task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/native-backend-equivalence-enforcement.json"
PROBES = [
    [101, 7592, 2088, 102],
    [101, 42, 31415, 102],
]


def _run_explicit(reg, name: str, ids: list[int]):
    return NeuralCapabilityVM(registry=reg).run(explicit_task(reg, name, ids)).final_output


def _run_abstract(reg, ids: list[int] | None = None):
    report = NeuralCapabilityVM(registry=reg).run(abstract_task(ids or PROBES[0]))
    return report.final_output, report.steps["probe"]


def run_case(case_id: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp045-enf-") as tmp:
        root = Path(tmp)
        if case_id == "torchscript_native_inference":
            reg, _ = build_registry(root / "vm", export_state="missing")
            out = _run_explicit(reg, TORCHSCRIPT_ID, PROBES[0])
            metrics = reg.last_isolated_worker_results[TORCHSCRIPT_ID]
            ok = out == canonical_expected_digest(PROBES[0]) and metrics["native_inference_calls"] == 1
            return {"observed": "correct" if ok else "wrong", "native_inference_calls": metrics["native_inference_calls"], "backend": TORCHSCRIPT_ID}

        if case_id == "export_native_inference":
            reg, _ = build_registry(root / "vm", torchscript_state="missing")
            out = _run_explicit(reg, EXPORT_ID, PROBES[0])
            metrics = reg.last_isolated_worker_results[EXPORT_ID]
            ok = out == canonical_expected_digest(PROBES[0]) and metrics["native_inference_calls"] == 1
            return {"observed": "correct" if ok else "wrong", "native_inference_calls": metrics["native_inference_calls"], "backend": EXPORT_ID}

        if case_id == "cross_backend_equivalence":
            reg, _ = build_registry(root / "vm")
            pairs = []
            for ids in PROBES:
                ts = _run_explicit(reg, TORCHSCRIPT_ID, ids)
                ex = _run_explicit(reg, EXPORT_ID, ids)
                pairs.append({"token_ids": ids, "torchscript": ts, "torch_export": ex, "equal": ts == ex == canonical_expected_digest(ids)})
            return {"observed": "equivalent" if all(p["equal"] for p in pairs) else "drift", "equivalent_probes": sum(p["equal"] for p in pairs), "total_probes": len(pairs), "pairs": pairs}

        if case_id == "abstract_prefers_stable_cached_choice":
            reg, _ = build_registry(root / "vm")
            out, step = _run_abstract(reg)
            return {"observed": "torchscript_selected" if step.selected_capability == TORCHSCRIPT_ID and out == canonical_expected_digest(PROBES[0]) else "wrong", "resolved_candidates": step.resolved_candidates, "selected": step.selected_capability}

        if case_id == "loader_unavailable_selects_export":
            reg, _ = build_registry(root / "vm")
            reg.artifact_loaders.loaders.pop(TORCHSCRIPT_LOADER, None)
            out, step = _run_abstract(reg)
            return {"observed": "export_selected" if step.selected_capability == EXPORT_ID and out == canonical_expected_digest(PROBES[0]) else "wrong", "rejections": step.resolution_rejections, "selected": step.selected_capability}

        if case_id == "artifact_missing_selects_export":
            reg, _ = build_registry(root / "vm", torchscript_state="missing", export_state="installed")
            out, step = _run_abstract(reg)
            return {"observed": "export_selected" if step.selected_capability == EXPORT_ID and out == canonical_expected_digest(PROBES[0]) else "wrong", "rejections": step.resolution_rejections, "selected": step.selected_capability}

        if case_id == "corrupt_primary_falls_back_export":
            reg, _ = build_registry(root / "vm", torchscript_state="source", export_state="source", torchscript_bad_source=True)
            out, step = _run_abstract(reg)
            return {"observed": "export_selected" if step.selected_capability == EXPORT_ID and out == canonical_expected_digest(PROBES[0]) else "wrong", "resolved_candidates": step.resolved_candidates, "selected": step.selected_capability}

        if case_id == "cached_export_beats_acquirable_torchscript":
            reg, _ = build_registry(root / "vm", torchscript_state="source", export_state="installed")
            out, step = _run_abstract(reg)
            return {"observed": "export_selected" if step.selected_capability == EXPORT_ID and out == canonical_expected_digest(PROBES[0]) else "wrong", "resolved_candidates": step.resolved_candidates, "selected": step.selected_capability}

        if case_id == "untrusted_export_filtered":
            reg, _ = build_registry(root / "vm", torchscript_state="installed", export_state="installed", export_trusted=False)
            out, step = _run_abstract(reg)
            rejected = dict(step.resolution_rejections)
            ok = step.selected_capability == TORCHSCRIPT_ID and rejected.get(EXPORT_ID) == "publisher_key_untrusted"
            return {"observed": "torchscript_selected" if ok and out == canonical_expected_digest(PROBES[0]) else "wrong", "rejections": step.resolution_rejections, "selected": step.selected_capability}

        if case_id == "no_backend_available_preworker":
            reg, _ = build_registry(root / "vm", torchscript_state="missing", export_state="missing")
            before = reg.isolated_worker_executor.starts
            try:
                _run_abstract(reg)
                observed = "allowed"
            except ExecutionFailed:
                observed = "preworker_rejected" if reg.isolated_worker_executor.starts == before else "worker_started"
            return {"observed": observed, "worker_start_delta": reg.isolated_worker_executor.starts - before}

        raise ValueError(case_id)


def make_report(rows: list[dict], raw: bytes, *, partial: bool = False) -> dict:
    return {
        "experiment": 45,
        "runtime_backends": ["TorchScript/LibTorch", "torch.export/ATen"],
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "partial": partial,
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "native_backend_controls_passed": sum(r["passed"] for r in rows if r["id"] in {"torchscript_native_inference", "export_native_inference"}),
        "equivalence_probes_passed": next((r.get("equivalent_probes", 0) for r in rows if r["id"] == "cross_backend_equivalence"), 0),
        "equivalence_probe_total": len(PROBES),
        "automatic_backend_fallbacks": sum(r["passed"] for r in rows if r["id"] in {"loader_unavailable_selects_export", "artifact_missing_selects_export", "corrupt_primary_falls_back_export", "cached_export_beats_acquirable_torchscript"}),
        "preworker_rejection_passed": sum(r["passed"] for r in rows if r["id"] == "no_backend_available_preworker"),
        "api_calls": 0,
        "results": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--case-ids", default="", help="comma-separated subset for fresh-process batching")
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    cases = json.loads(raw)
    requested = tuple(item.strip() for item in args.case_ids.split(",") if item.strip())
    if requested:
        by_id = {case["id"]: case for case in cases}
        cases = [by_id[item] for item in requested]
    rows = []
    for case in cases:
        observed = run_case(case["id"])
        rows.append({**case, **observed, "passed": observed["observed"] == case["expected"]})
    report = make_report(rows, raw, partial=bool(requested))
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
