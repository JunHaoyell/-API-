from __future__ import annotations

import argparse
import hashlib
import json
import platform
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from experiments.browser_opfs_fixture import (
    BrowserFixtureServer,
    find_browser_executable,
    model_descriptor,
    ort_web_package_version,
)
from experiments.independent_engine_fixture import expected_values

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/browser-opfs-enforcement.json"
TOLERANCE = 1e-5
DEFAULT_IDS = [101, 7592, 2088, 102]
ALT_IDS = [101, 42, 31415, 102]


def _normalized(ids: list[int]) -> list[float]:
    return [value / 65535.0 for value in ids]


def _browser_args() -> list[str]:
    if platform.system().lower() == "linux":
        return ["--no-sandbox"]
    return []


def _run_page(server: BrowserFixtureServer, profile: Path, *, source: str, cache: str, ids: list[int] | None = None) -> dict:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Experiment 048 requires playwright; install requirements-048.txt") from exc

    browser = find_browser_executable()
    if not browser:
        raise RuntimeError("No Chrome/Chromium/Edge executable found; set EXP048_BROWSER to the browser executable")

    query: dict[str, str] = {"source": source, "cache": cache}
    if ids is not None:
        query["input"] = ",".join(f"{value / 65535.0:.12g}" for value in ids)
    url = f"{server.base_url}/index.html?{urlencode(query)}"

    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(
                str(profile),
                executable_path=browser,
                headless=True,
                args=_browser_args(),
            )
        except Exception as exc:
            raise RuntimeError(f"Unable to launch target Chromium browser: {exc}") from exc
        try:
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(url, wait_until="load", timeout=30_000)
                page.wait_for_function("window.__EXP048_DONE__ === true", timeout=30_000)
                result = page.evaluate("window.__EXP048_RESULT__")
            except Exception as exc:
                raise RuntimeError(
                    "Experiment 048 browser navigation/execution failed. "
                    "The target host must allow localhost secure-context browser tests. "
                    f"Original error: {exc}"
                ) from exc
            if not isinstance(result, dict):
                raise RuntimeError(f"browser harness returned invalid result: {result!r}")
            return result
        finally:
            context.close()


def _output_matches(result: dict, ids: list[int]) -> tuple[bool, float]:
    actual = result.get("output") or []
    expected = expected_values(ids)
    if len(actual) != 2:
        return False, float("inf")
    max_diff = max(abs(float(a) - float(b)) for a, b in zip(actual, expected))
    return max_diff <= TOLERANCE, max_diff


def _cold(server: BrowserFixtureServer, profile: Path, ids: list[int] | None = None) -> tuple[dict, dict]:
    server.state.reset()
    result = _run_page(server, profile, source="good", cache="delete", ids=ids)
    metrics = {
        "model_requests": server.state.model_requests,
        "remote_inference_requests": server.state.remote_inference_requests,
    }
    return result, metrics


def run_case(case_id: str) -> dict:
    version = ort_web_package_version()
    if version != "1.29.0":
        raise RuntimeError(
            f"Experiment 048 requires browser/experiment048 node_modules/onnxruntime-web 1.29.0, got {version!r}; "
            "run: npm install --prefix browser/experiment048"
        )

    with tempfile.TemporaryDirectory(prefix="vdnc-exp048-profile-") as tmp:
        profile = Path(tmp) / "profile"
        with BrowserFixtureServer() as server:
            if case_id == "cold_opfs_acquisition":
                result, net = _cold(server, profile)
                match, max_diff = _output_matches(result, DEFAULT_IDS) if result.get("ok") else (False, float("inf"))
                ok = (
                    result.get("ok") is True
                    and result.get("acquired") is True
                    and result.get("opfsAvailable") is True
                    and result.get("manualFilePickerUsed") is False
                    and result.get("modelDigest") == model_descriptor()["modelSha256"]
                    and net["model_requests"] == 1
                    and net["remote_inference_requests"] == 0
                    and match
                )
                return {"observed": "correct" if ok else "wrong", "browser": result, "network": net, "max_abs_diff": max_diff}

            if case_id == "warm_restart_no_model_fetch":
                first, _ = _cold(server, profile)
                server.state.reset()
                second = _run_page(server, profile, source="good", cache="keep")
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                match, max_diff = _output_matches(second, DEFAULT_IDS) if second.get("ok") else (False, float("inf"))
                ok = first.get("ok") is True and second.get("ok") is True and second.get("acquired") is False and net["model_requests"] == 0 and match
                return {"observed": "correct" if ok else "wrong", "browser": second, "network": net, "max_abs_diff": max_diff}

            if case_id == "warm_restart_source_unavailable":
                first, _ = _cold(server, profile)
                server.state.reset()
                second = _run_page(server, profile, source="offline", cache="keep")
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                match, max_diff = _output_matches(second, DEFAULT_IDS) if second.get("ok") else (False, float("inf"))
                ok = first.get("ok") is True and second.get("ok") is True and second.get("acquired") is False and net["model_requests"] == 0 and match
                return {"observed": "correct" if ok else "wrong", "browser": second, "network": net, "max_abs_diff": max_diff}

            if case_id == "corrupt_cache_repaired":
                first, _ = _cold(server, profile)
                server.state.reset()
                second = _run_page(server, profile, source="good", cache="corrupt")
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                match, max_diff = _output_matches(second, DEFAULT_IDS) if second.get("ok") else (False, float("inf"))
                ok = first.get("ok") is True and second.get("ok") is True and second.get("repaired") is True and net["model_requests"] == 1 and match
                return {"observed": "correct" if ok else "wrong", "browser": second, "network": net, "max_abs_diff": max_diff}

            if case_id == "corrupt_cache_source_unavailable_fail_closed":
                first, _ = _cold(server, profile)
                server.state.reset()
                second = _run_page(server, profile, source="offline", cache="corrupt")
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                ok = (
                    first.get("ok") is True
                    and second.get("ok") is False
                    and str(second.get("error", "")).startswith("model_fetch_failed:503")
                    and second.get("counters", {}).get("inferenceCalls") == 0
                    and net["model_requests"] == 1
                    and net["remote_inference_requests"] == 0
                )
                return {"observed": "rejected" if ok else "wrong", "browser": second, "network": net}

            if case_id == "tampered_source_rejected":
                server.state.reset()
                result = _run_page(server, profile, source="corrupt", cache="delete")
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                ok = result.get("ok") is False and str(result.get("error", "")).startswith("model_integrity_failed:sha256:") and result.get("counters", {}).get("inferenceCalls") == 0 and net["model_requests"] == 1
                return {"observed": "rejected" if ok else "wrong", "browser": result, "network": net}

            if case_id == "truncated_source_rejected":
                server.state.reset()
                result = _run_page(server, profile, source="truncated", cache="delete")
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                ok = result.get("ok") is False and str(result.get("error", "")).startswith("model_integrity_failed:size:") and result.get("counters", {}).get("inferenceCalls") == 0 and net["model_requests"] == 1
                return {"observed": "rejected" if ok else "wrong", "browser": result, "network": net}

            if case_id == "different_inputs_change_output":
                first, _ = _cold(server, profile, DEFAULT_IDS)
                server.state.reset()
                second = _run_page(server, profile, source="offline", cache="keep", ids=ALT_IDS)
                net = {"model_requests": server.state.model_requests, "remote_inference_requests": server.state.remote_inference_requests}
                first_match, first_diff = _output_matches(first, DEFAULT_IDS) if first.get("ok") else (False, float("inf"))
                second_match, second_diff = _output_matches(second, ALT_IDS) if second.get("ok") else (False, float("inf"))
                different = first.get("output") != second.get("output")
                ok = first_match and second_match and different and net["model_requests"] == 0
                return {
                    "observed": "different" if ok else "wrong", "first_output": first.get("output"),
                    "second_output": second.get("output"), "first_max_abs_diff": first_diff,
                    "second_max_abs_diff": second_diff, "network": net,
                }

            if case_id == "ort_web_wasm_local_inference":
                result, net = _cold(server, profile)
                match, max_diff = _output_matches(result, DEFAULT_IDS) if result.get("ok") else (False, float("inf"))
                counters = result.get("counters", {})
                ok = (
                    result.get("ok") is True
                    and result.get("runtimeFamily") == "ONNX Runtime Web/WASM"
                    and result.get("secureContext") is True
                    and counters.get("inferenceCalls") == 1
                    and counters.get("remoteInferenceApiCalls") == 0
                    and net["remote_inference_requests"] == 0
                    and match
                )
                return {"observed": "correct" if ok else "wrong", "browser": result, "network": net, "max_abs_diff": max_diff}

            if case_id == "no_remote_inference_api":
                result, net = _cold(server, profile)
                counters = result.get("counters", {})
                ok = result.get("ok") is True and counters.get("remoteInferenceApiCalls") == 0 and net["remote_inference_requests"] == 0
                return {"observed": "zero" if ok else "wrong", "browser": result, "network": net}

            raise ValueError(case_id)


def make_report(rows: list[dict], raw: bytes, *, partial: bool = False) -> dict:
    return {
        "experiment": 48,
        "runtime_family": "ONNX Runtime Web/WASM",
        "storage": "Origin Private File System (OPFS)",
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "partial": partial,
        "total": len(rows),
        "passed": sum(bool(row["passed"]) for row in rows),
        "cold_acquisition_passed": sum(row["passed"] for row in rows if row["id"] == "cold_opfs_acquisition"),
        "warm_no_model_fetch_passed": sum(row["passed"] for row in rows if row["id"] in {"warm_restart_no_model_fetch", "warm_restart_source_unavailable"}),
        "integrity_fail_closed_passed": sum(row["passed"] for row in rows if row["id"] in {"corrupt_cache_source_unavailable_fail_closed", "tampered_source_rejected", "truncated_source_rejected"}),
        "repair_passed": sum(row["passed"] for row in rows if row["id"] == "corrupt_cache_repaired"),
        "local_inference_passed": sum(row["passed"] for row in rows if row["id"] in {"different_inputs_change_output", "ort_web_wasm_local_inference"}),
        "remote_ai_api_zero_passed": sum(row["passed"] for row in rows if row["id"] == "no_remote_inference_api"),
        "results": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--case-ids", default="")
    args = ap.parse_args()
    raw = CORPUS.read_bytes()
    cases = json.loads(raw)
    requested = tuple(item.strip() for item in args.case_ids.split(",") if item.strip())
    if requested:
        by_id = {case["id"]: case for case in cases}
        cases = [by_id[item] for item in requested]
    rows = []
    for case in cases:
        result = run_case(case["id"])
        rows.append({**case, **result, "passed": result["observed"] == case["expected"]})
    report = make_report(rows, raw, partial=bool(requested))
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
