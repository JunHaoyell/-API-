from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from vdnc_vm.platform_sandbox import detect_platform_sandbox

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-044"


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=ROOT)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-regression", action="store_true", help="also run all 347 historical+044 unit tests")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    python = sys.executable
    try:
        import psutil
        import torch
    except Exception:
        print("环境预检：缺少 psutil/torch；请运行 python3 -m pip install -r requirements-044.txt")
        raise
    sandbox = detect_platform_sandbox()
    print("环境预检：")
    print(f"- Python: {sys.version.split()[0]}")
    print(f"- PyTorch: {torch.__version__}")
    print(f"- psutil: {psutil.__version__}")
    print("- native runtime: TorchScript / LibTorch CPU reference backend")
    print(f"- platform sandbox backend: {sandbox.backend}")
    print(f"- available: {sandbox.available}")
    print(f"- kernel enforced: {sandbox.kernel_enforced}")
    print(f"- detail: {sandbox.detail}")
    if not sandbox.available:
        raise SystemExit("Experiment 044 requires an available native platform sandbox backend")

    legacy = OUT / "native-runtime-legacy.json"
    hardened = OUT / "native-runtime-hardened.json"
    enforcement = OUT / "native-runtime-enforcement.json"
    run([python, "-m", "experiments.native_runtime_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.native_runtime_boundary", "--mode", "hardened", "--output", str(hardened)])
    run([python, "-m", "experiments.native_runtime_enforcement", "--output", str(enforcement)])

    targeted_methods = [
        "test_different_inputs_change_native_output",
        "test_hardened_vm_is_zero_copy_and_zero_rehash",
        "test_hardened_vm_runs_real_native_inference",
        "test_kernel_sandbox_denies_native_host_read_and_write",
        "test_kernel_sandbox_denies_native_model_mutation",
        "test_kernel_sandbox_denies_native_network_and_exec",
        "test_legacy_native_host_read_is_actually_allowed",
        "test_private_scratch_remains_available",
        "test_tamper_is_rejected_before_worker_start",
        "test_torchscript_artifact_is_loadable_by_libtorch",
    ]
    print("Experiment 044 targeted tests：10 fresh Python processes", flush=True)
    for method in targeted_methods:
        run([
            python, "-m", "unittest",
            f"tests.test_native_runtime_sandbox.NativeRuntimeSandboxTests.{method}",
        ])
    total_tests = 10
    if args.full_regression:
        historical_batches = [
            ([
                "tests.test_artifact_identity", "tests.test_bundle_atomic_publication",
                "tests.test_capability_contracts", "tests.test_capability_manifests",
                "tests.test_capability_resolution", "tests.test_concurrent_acquisition",
                "tests.test_dependency_roles", "tests.test_device_resource_resolution",
                "tests.test_entity_metrics", "tests.test_executable_schemas",
                "tests.test_execution_outcomes", "tests.test_http_acquisition",
                "tests.test_isolated_worker_containment", "tests.test_outcome_routing",
                "tests.test_persistent_artifact_cache",
            ], 141),
            ([
                "tests.test_platform_os_sandbox_attestation", "tests.test_public_text_transformer_runtime",
                "tests.test_public_transformer_runtime", "tests.test_publisher_identity",
                "tests.test_real_neural_execution", "tests.test_relation_evidence",
                "tests.test_relation_verifier", "tests.test_release_freshness",
                "tests.test_resumable_chunk_verification", "tests.test_runtime_budget_enforcement",
                "tests.test_verified_acquisition", "tests.test_verifier_profiles",
                "tests.test_vm", "tests.test_worker_io_confinement",
            ], 196),
        ]
        for index, (batch, expected) in enumerate(historical_batches, 1):
            print(f"历史回归 batch {index}/2：{expected} tests", flush=True)
            run([python, "-m", "unittest", *batch])
            total_tests += expected

    l = json.loads(legacy.read_text("utf-8"))
    h = json.loads(hardened.read_text("utf-8"))
    e = json.loads(enforcement.read_text("utf-8"))
    print("\n关键指标对照：")
    print(f"- naive native-runtime integration：{l['unsafe_passes']}/{l['adversarial']} 对抗场景违反 044 不变量")
    print(f"- OS-sandboxed LibTorch runtime：{h['unsafe_passes']}/{h['adversarial']} 违反不变量；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(f"- real native inference controls：{e['native_inference_passed']}/2")
    print(f"- native syscall kernel denial：{e['native_os_denials_passed']}/{e['native_os_denial_cases']}")
    print(f"- zero-copy handoff：{e['zero_copy_passed']}/1")
    print(f"- attested warm start / worker rehash elision：{e['attested_warm_start_passed']}/1")
    print(f"- OS denial 后 host 继续执行：{e['host_survival_passed']}/1")
    print(f"- artifact tamper pre-worker rejection：{e['tamper_preworker_passed']}/1")
    print(f"- 外部 AI API：0")
    if args.full_regression:
        print(f"- 全量回归：141 + 196 + 10 = {total_tests} tests 全部通过")
    else:
        print(f"- 044 targeted tests：{total_tests}/10；完整 347 项回归使用 --full-regression")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
