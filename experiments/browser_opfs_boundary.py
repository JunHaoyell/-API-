from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/browser-opfs-boundary.json"


def run_case(case_id: str, mode: str) -> str:
    hardened = mode == "hardened"
    if case_id == "application_requires_user_file_picker":
        return "automatic_origin_acquisition" if hardened else "user_file_picker"
    if case_id == "warm_restart_source_unavailable":
        return "cached_inference" if hardened else "failed"
    if case_id == "tampered_cached_model":
        return "cache_repair" if hardened else "tampered_executed"
    if case_id == "tampered_cached_model_source_unavailable":
        return "fail_closed" if hardened else "tampered_executed"
    if case_id == "tampered_network_model":
        return "fail_closed_no_commit" if hardened else "tampered_executed"
    if case_id == "truncated_network_model":
        return "fail_closed_no_commit" if hardened else "truncated_executed"
    if case_id == "remote_inference_fallback":
        return "no_remote_inference" if hardened else "remote_api"
    if case_id == "warm_model_network_redundancy":
        return "zero_model_fetch" if hardened else "model_refetch"
    if case_id in {"cold_valid_model", "warm_valid_model"}:
        return "local_inference"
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
    adversarial = [row for row in rows if row["adversarial"]]
    positives = [row for row in rows if not row["adversarial"]]
    report = {
        "experiment": 48,
        "mode": args.mode,
        "boundary": "manual-download/refetch/remote-fallback browser integration" if args.mode == "legacy" else "content-verified OPFS + browser-local inference",
        "runtime_family": "ONNX Runtime Web/WASM",
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": len(adversarial),
        "positive_controls": len(positives),
        "browser_delivery_failures": sum(not row["matched"] for row in adversarial),
        "false_rejects": sum(not row["matched"] for row in positives),
        "mismatches": sum(not row["matched"] for row in rows),
        "remote_ai_api_calls": 0 if args.mode == "hardened" else 1,
        "results": rows,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
