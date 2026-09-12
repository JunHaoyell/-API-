from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
from pathlib import Path

from experiments.independent_engine_fixture import (
    C_ID, TORCH_ID, TORCH_LOADER,
    abstract_task, build_registry, expected_digest, explicit_task,
)
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/independent-engine-enforcement.json"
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
    with tempfile.TemporaryDirectory(prefix="vdnc-exp046-enf-") as tmp:
        root = Path(tmp)
        if case_id == "torch_export_native_inference":
            reg, _ = build_registry(root / "vm", c_state="missing")
            out, metrics = _run_explicit(reg, TORCH_ID, PROBES[0])
            ok = (
                out == expected_digest(PROBES[0])
                and metrics["native_inference_calls"] == 1
                and metrics.get("runtime_family") == "PyTorch/ATen"
            )
            return {
                "observed": "correct" if ok else "wrong",
                "native_inference_calls": metrics["native_inference_calls"],
                "native_output": metrics["native_output"],
                "engine": metrics.get("runtime_family"),
                "sandbox": metrics["platform_sandbox_backend"],
            }

        if case_id == "standalone_c_native_inference":
            reg, _ = build_registry(root / "vm", torch_state="missing")
            out, metrics = _run_explicit(reg, C_ID, PROBES[0])
            ok = (
                out == expected_digest(PROBES[0])
                and metrics["native_inference_calls"] == 1
                and metrics.get("runtime_family") == "standalone-C/libm"
            )
            return {
                "observed": "correct" if ok else "wrong",
                "native_inference_calls": metrics["native_inference_calls"],
                "native_output": metrics["native_output"],
                "engine": metrics.get("runtime_family"),
                "sandbox": metrics["platform_sandbox_backend"],
            }

        if case_id == "cross_engine_equivalence":
            reg, _ = build_registry(root / "vm")
            pairs = []
            for ids in PROBES:
                torch_out, torch_metrics = _run_explicit(reg, TORCH_ID, ids)
                c_out, c_metrics = _run_explicit(reg, C_ID, ids)
                tvals = [float(v) for v in torch_metrics["native_output"]]
                cvals = [float(v) for v in c_metrics["native_output"]]
                max_abs_diff = max(abs(a - b) for a, b in zip(tvals, cvals))
                equal = (
                    torch_out == c_out == expected_digest(ids)
                    and len(tvals) == len(cvals) == 2
                    and math.isfinite(max_abs_diff)
                    and max_abs_diff <= TOLERANCE
                )
                pairs.append({
                    "token_ids": ids,
                    "torch_output": tvals,
                    "c_output": cvals,
                    "max_abs_diff": max_abs_diff,
                    "canonical_equal": torch_out == c_out,
                    "torch_runtime_family": torch_metrics.get("runtime_family"),
                    "c_runtime_family": c_metrics.get("runtime_family"),
                    "equal": equal,
                })
            return {
                "observed": "equivalent" if all(p["equal"] for p in pairs) else "drift",
                "equivalent_probes": sum(p["equal"] for p in pairs),
                "total_probes": len(pairs),
                "tolerance": TOLERANCE,
                "pairs": pairs,
            }

        if case_id == "abstract_prefers_smaller_c_choice":
            reg, _ = build_registry(root / "vm")
            out, step = _run_abstract(reg)
            ok = step.selected_capability == C_ID and out == expected_digest(PROBES[0])
            return {
                "observed": "c_selected" if ok else "wrong",
                "resolved_candidates": step.resolved_candidates,
                "selected": step.selected_capability,
            }

        if case_id == "torch_loader_unavailable_selects_c":
            reg, _ = build_registry(root / "vm")
            reg.artifact_loaders.loaders.pop(TORCH_LOADER, None)
            out, step = _run_abstract(reg)
            ok = step.selected_capability == C_ID and out == expected_digest(PROBES[0])
            return {
                "observed": "c_selected" if ok else "wrong",
                "rejections": step.resolution_rejections,
                "selected": step.selected_capability,
            }

        if case_id == "torch_artifact_missing_selects_c":
            reg, _ = build_registry(root / "vm", torch_state="missing", c_state="installed")
            out, step = _run_abstract(reg)
            ok = step.selected_capability == C_ID and out == expected_digest(PROBES[0])
            return {
                "observed": "c_selected" if ok else "wrong",
                "rejections": step.resolution_rejections,
                "selected": step.selected_capability,
            }

        if case_id == "corrupt_torch_falls_back_c":
            reg, _ = build_registry(
                root / "vm",
                torch_state="source",
                c_state="source",
                torch_bad_source=True,
                torch_min_ram_bytes=128 * 1024 * 1024,
                c_min_ram_bytes=512 * 1024 * 1024,
            )
            out, step = _run_abstract(reg)
            routed = [(r.capability, r.outcome, r.action) for r in step.routes]
            ok = (
                step.selected_capability == C_ID
                and out == expected_digest(PROBES[0])
                and any(cap == TORCH_ID and outcome == "artifact_acquisition_integrity_failed" and action == "fallback" for cap, outcome, action in routed)
            )
            return {
                "observed": "c_selected" if ok else "wrong",
                "resolved_candidates": step.resolved_candidates,
                "routes": routed,
                "selected": step.selected_capability,
            }

        if case_id == "cached_torch_beats_acquirable_c":
            reg, _ = build_registry(root / "vm", torch_state="installed", c_state="source")
            out, step = _run_abstract(reg)
            ok = step.selected_capability == TORCH_ID and out == expected_digest(PROBES[0])
            return {
                "observed": "torch_selected" if ok else "wrong",
                "resolved_candidates": step.resolved_candidates,
                "selected": step.selected_capability,
            }

        if case_id == "untrusted_c_filtered":
            reg, _ = build_registry(root / "vm", torch_state="installed", c_state="installed", c_trusted=False)
            out, step = _run_abstract(reg)
            rejected = dict(step.resolution_rejections)
            ok = (
                step.selected_capability == TORCH_ID
                and rejected.get(C_ID) == "publisher_key_untrusted"
                and out == expected_digest(PROBES[0])
            )
            return {
                "observed": "torch_selected" if ok else "wrong",
                "rejections": step.resolution_rejections,
                "selected": step.selected_capability,
            }

        if case_id == "no_engine_available_preworker":
            reg, _ = build_registry(root / "vm", torch_state="missing", c_state="missing")
            before = reg.isolated_worker_executor.starts
            try:
                _run_abstract(reg)
                observed = "allowed"
            except ExecutionFailed:
                observed = "preworker_rejected" if reg.isolated_worker_executor.starts == before else "worker_started"
            return {
                "observed": observed,
                "worker_start_delta": reg.isolated_worker_executor.starts - before,
            }

        raise ValueError(case_id)


def make_report(rows: list[dict], raw: bytes, *, partial: bool = False) -> dict:
    return {
        "experiment": 46,
        "runtime_families": ["PyTorch/ATen", "standalone-C/libm"],
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "partial": partial,
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "native_engine_controls_passed": sum(
            r["passed"] for r in rows if r["id"] in {"torch_export_native_inference", "standalone_c_native_inference"}
        ),
        "equivalence_probes_passed": next(
            (r.get("equivalent_probes", 0) for r in rows if r["id"] == "cross_engine_equivalence"), 0
        ),
        "equivalence_probe_total": len(PROBES),
        "automatic_engine_selection_fallbacks": sum(
            r["passed"] for r in rows if r["id"] in {
                "torch_loader_unavailable_selects_c",
                "torch_artifact_missing_selects_c",
                "corrupt_torch_falls_back_c",
                "cached_torch_beats_acquirable_c",
            }
        ),
        "untrusted_engine_filtering_passed": sum(r["passed"] for r in rows if r["id"] == "untrusted_c_filtered"),
        "preworker_rejection_passed": sum(r["passed"] for r in rows if r["id"] == "no_engine_available_preworker"),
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
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
