from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from vdnc_vm.platform_sandbox import detect_platform_sandbox

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-043"


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=ROOT)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    python = sys.executable
    try:
        import psutil
    except Exception:
        print("环境预检：缺少 psutil；请运行 python3 -m pip install -r requirements-043.txt")
        raise

    sandbox = detect_platform_sandbox()
    print("环境预检：")
    print(f"- Python: {sys.version.split()[0]}")
    print(f"- psutil: {psutil.__version__}")
    print(f"- platform sandbox backend: {sandbox.backend}")
    print(f"- available: {sandbox.available}")
    print(f"- kernel enforced: {sandbox.kernel_enforced}")
    print(f"- detail: {sandbox.detail}")
    if not sandbox.available:
        raise SystemExit(
            "Experiment 043 requires an available native platform sandbox backend on this host"
        )

    legacy = OUT / "platform-sandbox-attestation-legacy.json"
    hardened = OUT / "platform-sandbox-attestation-hardened.json"
    enforcement = OUT / "platform-sandbox-attestation-enforcement.json"

    run([
        python, "-m", "experiments.platform_sandbox_attestation_boundary",
        "--mode", "legacy", "--output", str(legacy),
    ])
    run([
        python, "-m", "experiments.platform_sandbox_attestation_boundary",
        "--mode", "hardened", "--output", str(hardened),
    ])
    run([
        python, "-m", "experiments.platform_sandbox_attestation_enforcement",
        "--output", str(enforcement),
    ])
    # Full regression is intentionally split across two fresh Python
    # processes. This preserves isolation from historical thread/process
    # fixtures while avoiding a single long-lived unittest interpreter.
    test_batches = [
        [
            "tests.test_artifact_identity",
            "tests.test_bundle_atomic_publication",
            "tests.test_capability_contracts",
            "tests.test_capability_manifests",
            "tests.test_capability_resolution",
            "tests.test_concurrent_acquisition",
            "tests.test_dependency_roles",
            "tests.test_device_resource_resolution",
            "tests.test_entity_metrics",
            "tests.test_executable_schemas",
            "tests.test_execution_outcomes",
            "tests.test_http_acquisition",
            "tests.test_isolated_worker_containment",
            "tests.test_outcome_routing",
            "tests.test_persistent_artifact_cache",
        ],
        [
            "tests.test_platform_os_sandbox_attestation",
            "tests.test_public_text_transformer_runtime",
            "tests.test_public_transformer_runtime",
            "tests.test_publisher_identity",
            "tests.test_real_neural_execution",
            "tests.test_relation_evidence",
            "tests.test_relation_verifier",
            "tests.test_release_freshness",
            "tests.test_resumable_chunk_verification",
            "tests.test_runtime_budget_enforcement",
            "tests.test_verified_acquisition",
            "tests.test_verifier_profiles",
            "tests.test_vm",
            "tests.test_worker_io_confinement",
        ],
    ]
    expected_batch_counts = [141, 196]
    test_count = 0
    for index, (batch, expected) in enumerate(zip(test_batches, expected_batch_counts), start=1):
        print(f"全量测试 batch {index}/2：{expected} tests", flush=True)
        command = [python, "-m", "unittest", *batch]
        completed = subprocess.run(command, cwd=ROOT, check=False)
        if completed.returncode != 0:
            raise subprocess.CalledProcessError(completed.returncode, command)
        test_count += expected
    print(f"全量测试：2/2 fresh-process batches，{test_count} tests，全部通过")

    l = json.loads(legacy.read_text("utf-8"))
    h = json.loads(hardened.read_text("utf-8"))
    e = json.loads(enforcement.read_text("utf-8"))

    print("\n关键指标对照：")
    print(
        f"- 042 Python-policy / non-attested boundary：{l['unsafe_passes']}/{l['adversarial']} "
        "对抗场景违反 043 不变量"
    )
    print(
        f"- native OS sandbox + authenticated cache attestation：{h['unsafe_passes']}/{h['adversarial']} "
        f"违反 043 不变量；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝"
    )
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(
        f"- native syscall kernel denial：{e['native_os_denials_passed']}/"
        f"{e['native_os_denial_cases']}"
    )
    print(
        f"- authenticated cache attestation：{e['attestation_cases_passed']}/"
        f"{e['attestation_cases']}"
    )
    print(f"- full VM native sandbox path：{e['full_vm_passed']}/1")
    print(f"- private scratch positive control：{e['scratch_positive_passed']}/1")
    print(f"- OS denial 后 host 继续执行：{e['host_survival_passed']}/1")
    print(f"- 全量测试：2/2 fresh-process batches，{test_count} tests 全部通过")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
