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
CORPUS = ROOT / "benchmarks/onnxruntime-engine-enforcement.json"
PROBES = [
    [101, 7592, 2088, 102],
    [101, 42, 31415, 102],
]
TOLERANCE = 1e-6


def _run_explicit(reg, name: str, ids: list[int]):
    report = NeuralCapabilityVM(registry=reg).run(explicit_task(reg, name, ids))
    return report.final_output, reg.last_isolated_worker_results[name]


def _run_abstract(reg, ids: list[int] | None = None):
    report = NeuralCapabilityVM(registry=reg).run(abstract_task(ids or PROBES[0]))
    return report.final_output, report.steps["probe"]


def run_case(case_id: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp047-enf-") as tmp:
        root = Path(tmp)
        if case_id == "torch_export_native_inference":
            reg, _ = build_registry(root / "vm", onnx_state="missing")
            out, metrics = _run_explicit(reg, TORCH_ID, PROBES[0])
            ok = (
                out == expected_digest(PROBES[0])
                and metrics["native_inference_calls"] == 1
                and metrics.get("runtime_family") == "PyTorch/ATen"
            )
            return {"observed": "correct" if ok else "wrong", "metrics": metrics}

        if case_id == "onnxruntime_native_inference":
            reg, _ = build_registry(root / "vm", torch_state="missing")
            out, metrics = _run_explicit(reg, ONNX_ID, PROBES[0])
            ok = (
                out == expected_digest(PROBES[0])
                and metrics["native_inference_calls"] == 1
                and metrics.get("runtime_family") == "ONNX Runtime/CPUExecutionProvider"
                and metrics.get("platform_sandbox_backend") not in {"", "none"}
                and metrics.get("artifact_rehash_bytes") == 0
            )
            return {"observed": "correct" if ok else "wrong", "metrics": metrics}

        if case_id == "cross_engine_equivalence":
            pairs = []
            equivalent = 0
            for index, ids in enumerate(PROBES):
                reg_t, _ = build_registry(root / f"torch-{index}", onnx_state="missing")
                torch_out, torch_metrics = _run_explicit(reg_t, TORCH_ID, ids)
                reg_o, _ = build_registry(root / f"onnx-{index}", torch_state="missing")
                onnx_out, onnx_metrics = _run_explicit(reg_o, ONNX_ID, ids)
                tv = tuple(torch_metrics["native_output"])
                ov = tuple(onnx_metrics["native_output"])
                max_diff = max(abs(float(a) - float(b)) for a, b in zip(tv, ov))
                canonical_equal = torch_out == onnx_out == expected_digest(ids)
                ok = len(tv) == len(ov) == 2 and max_diff <= TOLERANCE and canonical_equal
                equivalent += int(ok)
                pairs.append({
                    "token_ids": ids,
                    "torch_output": list(tv),
                    "onnx_output": list(ov),
                    "max_abs_diff": max_diff,
                    "canonical_equal": canonical_equal,
                    "torch_sandbox": torch_metrics.get("platform_sandbox_backend"),
                    "onnx_sandbox": onnx_metrics.get("platform_sandbox_backend"),
                })
            return {
                "observed": "equivalent" if equivalent == len(PROBES) else "different",
                "equivalent_probes": equivalent,
                "total_probes": len(PROBES),
                "tolerance": TOLERANCE,
                "pairs": pairs,
            }

        if case_id == "abstract_prefers_smaller_onnx_choice":
            reg, meta = build_registry(root / "vm")
            out, step = _run_abstract(reg)
            sizes = {name: desc.size_bytes for name, (_, desc) in meta.items()}
            ok = step.selected_capability == ONNX_ID and out == expected_digest(PROBES[0]) and sizes[ONNX_ID] < sizes[TORCH_ID]
            return {"observed": "onnx_selected" if ok else "wrong", "selected": step.selected_capability, "sizes": sizes}

        if case_id == "onnx_loader_unavailable_selects_torch":
            reg, _ = build_registry(root / "vm")
            reg.artifact_loaders.loaders.pop(ONNX_LOADER, None)
            out, step = _run_abstract(reg)
            ok = step.selected_capability == TORCH_ID and out == expected_digest(PROBES[0])
            return {"observed": "torch_selected" if ok else "wrong", "rejections": step.resolution_rejections, "selected": step.selected_capability}

        if case_id == "onnx_artifact_missing_selects_torch":
            reg, _ = build_registry(root / "vm", onnx_state="missing", torch_state="installed")
            out, step = _run_abstract(reg)
            ok = step.selected_capability == TORCH_ID and out == expected_digest(PROBES[0])
            return {"observed": "torch_selected" if ok else "wrong", "rejections": step.resolution_rejections, "selected": step.selected_capability}

        if case_id == "corrupt_onnx_falls_back_torch":
            reg, _ = build_registry(
                root / "vm", onnx_state="source", torch_state="source", onnx_bad_source=True,
                onnx_min_ram_bytes=128 * 1024 * 1024, torch_min_ram_bytes=512 * 1024 * 1024,
            )
            out, step = _run_abstract(reg)
            routed = [(r.capability, r.outcome, r.action) for r in step.routes]
            ok = (
                step.selected_capability == TORCH_ID
                and out == expected_digest(PROBES[0])
                and any(cap == ONNX_ID and outcome == "artifact_acquisition_integrity_failed" and action == "fallback" for cap, outcome, action in routed)
            )
            return {"observed": "torch_selected" if ok else "wrong", "resolved_candidates": step.resolved_candidates, "routes": routed, "selected": step.selected_capability}

        if case_id == "cached_torch_beats_acquirable_onnx":
            reg, _ = build_registry(root / "vm", torch_state="installed", onnx_state="source")
            out, step = _run_abstract(reg)
            ok = step.selected_capability == TORCH_ID and out == expected_digest(PROBES[0])
            return {"observed": "torch_selected" if ok else "wrong", "resolved_candidates": step.resolved_candidates, "selected": step.selected_capability}

        if case_id == "untrusted_onnx_filtered":
            reg, _ = build_registry(root / "vm", torch_state="installed", onnx_state="installed", onnx_trusted=False)
            out, step = _run_abstract(reg)
            rejected = dict(step.resolution_rejections)
            ok = step.selected_capability == TORCH_ID and rejected.get(ONNX_ID) == "publisher_key_untrusted" and out == expected_digest(PROBES[0])
            return {"observed": "torch_selected" if ok else "wrong", "rejections": step.resolution_rejections, "selected": step.selected_capability}

        if case_id == "no_engine_available_preworker":
            reg, _ = build_registry(root / "vm", torch_state="missing", onnx_state="missing")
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
        "experiment": 47,
        "runtime_families": ["PyTorch/ATen", "ONNX Runtime/CPUExecutionProvider"],
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "partial": partial,
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "native_engine_controls_passed": sum(r["passed"] for r in rows if r["id"] in {"torch_export_native_inference", "onnxruntime_native_inference"}),
        "equivalence_probes_passed": next((r.get("equivalent_probes", 0) for r in rows if r["id"] == "cross_engine_equivalence"), 0),
        "equivalence_probe_total": len(PROBES),
        "automatic_engine_selection_fallbacks": sum(r["passed"] for r in rows if r["id"] in {
            "abstract_prefers_smaller_onnx_choice", "onnx_loader_unavailable_selects_torch",
            "onnx_artifact_missing_selects_torch", "corrupt_onnx_falls_back_torch",
            "cached_torch_beats_acquirable_onnx",
        }),
        "untrusted_engine_filtering_passed": sum(r["passed"] for r in rows if r["id"] == "untrusted_onnx_filtered"),
        "preworker_rejection_passed": sum(r["passed"] for r in rows if r["id"] == "no_engine_available_preworker"),
        "api_calls": 0,
        "results": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--case-ids", default="")
    args = ap.parse_args()
    raw = CORPUS.read_bytes(); cases = json.loads(raw)
    requested = tuple(item.strip() for item in args.case_ids.split(",") if item.strip())
    if requested:
        by_id = {case["id"]: case for case in cases}; cases = [by_id[item] for item in requested]
    rows = []
    for case in cases:
        observed = run_case(case["id"])
        rows.append({**case, **observed, "passed": observed["observed"] == case["expected"]})
    report = make_report(rows, raw, partial=bool(requested))
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
