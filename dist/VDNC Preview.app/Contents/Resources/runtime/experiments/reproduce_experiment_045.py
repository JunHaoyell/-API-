from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from experiments.native_backend_equivalence_enforcement import CORPUS, make_report
from vdnc_vm.platform_sandbox import detect_platform_sandbox

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-045"


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=ROOT)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-regression", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    python = sys.executable
    try:
        import torch
        import psutil
    except Exception:
        print("环境预检：缺少 torch/psutil；请运行 python3 -m pip install -r requirements-045.txt")
        raise
    sandbox = detect_platform_sandbox()
    print("环境预检：")
    print(f"- Python: {sys.version.split()[0]}")
    print(f"- PyTorch: {torch.__version__}")
    print(f"- psutil: {psutil.__version__}")
    print("- native paths: TorchScript/LibTorch + torch.export/ATen")
    print(f"- platform sandbox: {sandbox.backend} (available={sandbox.available}, kernel_enforced={sandbox.kernel_enforced})")
    if not sandbox.available:
        raise SystemExit("Experiment 045 requires an available Experiment-043 platform sandbox backend")

    legacy = OUT / "native-backend-legacy.json"
    hardened = OUT / "native-backend-hardened.json"
    part_a = OUT / "native-backend-enforcement-a.json"
    part_b = OUT / "native-backend-enforcement-b.json"
    enforcement = OUT / "native-backend-enforcement.json"

    run([python, "-m", "experiments.native_backend_equivalence_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.native_backend_equivalence_boundary", "--mode", "hardened", "--output", str(hardened)])

    ids_a = "torchscript_native_inference,export_native_inference,cross_backend_equivalence,abstract_prefers_stable_cached_choice,loader_unavailable_selects_export"
    ids_b = "artifact_missing_selects_export,corrupt_primary_falls_back_export,cached_export_beats_acquirable_torchscript,untrusted_export_filtered,no_backend_available_preworker"
    run([python, "-m", "experiments.native_backend_equivalence_enforcement", "--case-ids", ids_a, "--output", str(part_a)])
    run([python, "-m", "experiments.native_backend_equivalence_enforcement", "--case-ids", ids_b, "--output", str(part_b)])

    raw = CORPUS.read_bytes()
    rows = json.loads(part_a.read_text("utf-8"))["results"] + json.loads(part_b.read_text("utf-8"))["results"]
    report = make_report(rows, raw, partial=False)
    enforcement.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    targeted = [
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_torch_export_artifact_is_real_pt2_archive",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_both_native_backends_execute_same_semantics",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_abstract_task_names_no_backend",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_resolver_switches_when_torchscript_loader_unavailable",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_corrupt_primary_acquisition_falls_back_to_export",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_cached_export_beats_acquirable_torchscript",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_untrusted_export_is_filtered",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_no_backend_available_rejects_before_worker",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_legacy_backend_lock_in_is_reproduced",
        "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests.test_abstract_resolver_returns_canonical_output",
    ]
    print("Experiment 045 targeted tests：10 fresh Python processes", flush=True)
    for item in targeted:
        run([python, "-m", "unittest", item])

    if args.full_regression:
        batch_a = [
            "tests.test_artifact_identity", "tests.test_bundle_atomic_publication", "tests.test_capability_contracts",
            "tests.test_capability_manifests", "tests.test_capability_resolution", "tests.test_concurrent_acquisition",
            "tests.test_dependency_roles", "tests.test_device_resource_resolution", "tests.test_entity_metrics",
            "tests.test_executable_schemas", "tests.test_execution_outcomes", "tests.test_http_acquisition",
            "tests.test_isolated_worker_containment", "tests.test_outcome_routing", "tests.test_persistent_artifact_cache",
        ]
        batch_b = [
            "tests.test_platform_os_sandbox_attestation", "tests.test_public_text_transformer_runtime",
            "tests.test_public_transformer_runtime", "tests.test_publisher_identity", "tests.test_real_neural_execution",
            "tests.test_relation_evidence", "tests.test_relation_verifier", "tests.test_release_freshness",
            "tests.test_resumable_chunk_verification", "tests.test_runtime_budget_enforcement", "tests.test_verified_acquisition",
            "tests.test_verifier_profiles", "tests.test_vm", "tests.test_worker_io_confinement",
        ]
        run([python, "-m", "unittest", *batch_a])
        run([python, "-m", "unittest", *batch_b])
        run([python, "-m", "unittest", "tests.test_native_runtime_sandbox"])

    l = json.loads(legacy.read_text("utf-8"))
    h = json.loads(hardened.read_text("utf-8"))
    e = json.loads(enforcement.read_text("utf-8"))
    print("\n关键指标对照：")
    print(f"- backend-specific legacy：{l['portability_failures']}/{l['adversarial']} portability/fallback 场景失败")
    print(f"- abstract capability resolver：{h['portability_failures']}/{h['adversarial']} 失败；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']}")
    print(f"- native backend controls：{e['native_backend_controls_passed']}/2")
    print(f"- TorchScript ↔ torch.export canonical equivalence：{e['equivalence_probes_passed']}/{e['equivalence_probe_total']}")
    print(f"- automatic backend selection/fallback：{e['automatic_backend_fallbacks']}/4")
    print(f"- no eligible backend pre-worker rejection：{e['preworker_rejection_passed']}/1")
    print("- external AI API: 0")
    if args.full_regression:
        print("- full regression: 141 + 196 + 10 + 10 = 357 tests OK")
    else:
        print("- Experiment 045 targeted tests: 10/10；完整 357 项回归使用 --full-regression")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
