from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from experiments.onnxruntime_engine_enforcement import CORPUS, make_report
from experiments.onnxruntime_engine_fixture import onnx_model_bytes
from vdnc_vm.onnx_minimal import validate_reference_mlp
from vdnc_vm.platform_sandbox import detect_platform_sandbox

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-047"


def run(cmd: list[str]) -> None:
    import subprocess
    print("运行：" + " ".join(cmd), flush=True)
    completed = subprocess.run(cmd, cwd=ROOT, check=False)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def targeted_047() -> list[str]:
    cls = "tests.test_onnxruntime_engine.OnnxRuntimeEngineTests"
    return [
        f"{cls}.test_onnx_artifact_is_standard_wire_graph_without_pytorch_serialization",
        f"{cls}.test_onnx_artifact_weights_match_frozen_reference_semantics",
        f"{cls}.test_abstract_task_names_no_engine",
        f"{cls}.test_onnxruntime_executes_real_model_inside_sandbox",
        f"{cls}.test_pytorch_and_onnxruntime_are_numerically_equivalent",
        f"{cls}.test_resolver_switches_to_torch_when_onnx_loader_unavailable",
        f"{cls}.test_corrupt_onnx_acquisition_falls_back_to_torch",
        f"{cls}.test_cached_torch_beats_acquirable_onnx",
        f"{cls}.test_untrusted_onnx_engine_is_filtered",
        f"{cls}.test_no_engine_available_rejects_before_worker",
        f"{cls}.test_legacy_application_engine_lock_in_is_reproduced",
    ]


def targeted_046() -> list[str]:
    cls = "tests.test_independent_engine_family.IndependentEngineFamilyTests"
    return [
        f"{cls}.test_standalone_c_artifact_is_runtime_neutral_weight_blob",
        f"{cls}.test_cross_engine_outputs_are_numerically_equivalent",
        f"{cls}.test_abstract_task_names_no_engine",
        f"{cls}.test_resolver_prefers_smaller_cached_c_engine",
        f"{cls}.test_resolver_switches_to_c_when_torch_loader_unavailable",
        f"{cls}.test_corrupt_torch_acquisition_falls_back_to_c",
        f"{cls}.test_cached_torch_beats_acquirable_c",
        f"{cls}.test_untrusted_c_engine_is_filtered",
        f"{cls}.test_no_engine_available_rejects_before_worker",
        f"{cls}.test_abstract_resolver_returns_backend_neutral_digest",
    ]


def targeted_045() -> list[str]:
    cls = "tests.test_native_backend_equivalence.NativeBackendEquivalenceTests"
    return [
        f"{cls}.test_torch_export_artifact_is_real_pt2_archive",
        f"{cls}.test_both_native_backends_execute_same_semantics",
        f"{cls}.test_abstract_task_names_no_backend",
        f"{cls}.test_resolver_switches_when_torchscript_loader_unavailable",
        f"{cls}.test_corrupt_primary_acquisition_falls_back_to_export",
        f"{cls}.test_cached_export_beats_acquirable_torchscript",
        f"{cls}.test_untrusted_export_is_filtered",
        f"{cls}.test_no_backend_available_rejects_before_worker",
        f"{cls}.test_legacy_backend_lock_in_is_reproduced",
        f"{cls}.test_abstract_resolver_returns_canonical_output",
    ]


def targeted_044() -> list[str]:
    cls = "tests.test_native_runtime_sandbox.NativeRuntimeSandboxTests"
    return [
        f"{cls}.test_different_inputs_change_native_output",
        f"{cls}.test_hardened_vm_is_zero_copy_and_zero_rehash",
        f"{cls}.test_hardened_vm_runs_real_native_inference",
        f"{cls}.test_kernel_sandbox_denies_native_host_read_and_write",
        f"{cls}.test_kernel_sandbox_denies_native_model_mutation",
        f"{cls}.test_kernel_sandbox_denies_native_network_and_exec",
        f"{cls}.test_legacy_native_host_read_is_actually_allowed",
        f"{cls}.test_private_scratch_remains_available",
        f"{cls}.test_tamper_is_rejected_before_worker_start",
        f"{cls}.test_torchscript_artifact_is_loadable_by_libtorch",
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-regression", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    python = sys.executable

    try:
        import torch, psutil, numpy as np, onnxruntime as ort
    except Exception:
        print("环境预检失败：Experiment 047 需要 torch/psutil/numpy/onnxruntime；请先运行 python3 -m pip install -r requirements-047.txt")
        raise
    version = tuple(int(part) for part in ort.__version__.split(".")[:2])
    if version < (1, 30):
        raise SystemExit(f"Experiment 047 requires onnxruntime>=1.30.0, got {ort.__version__}")
    providers = tuple(ort.get_available_providers())
    if "CPUExecutionProvider" not in providers:
        raise SystemExit(f"ONNX Runtime CPUExecutionProvider unavailable: {providers}")
    sandbox = detect_platform_sandbox()
    model = onnx_model_bytes(); summary = validate_reference_mlp(model)
    print("环境预检：")
    print(f"- Python: {sys.version.split()[0]}")
    print(f"- PyTorch: {torch.__version__}")
    print(f"- ONNX Runtime: {ort.__version__}")
    print(f"- NumPy: {np.__version__}")
    print(f"- ONNX providers: {providers}")
    print(f"- ONNX artifact bytes: {len(model)}")
    print(f"- ONNX IR/opset: {summary['ir_version']} / {summary['opsets']}")
    print("- runtime families: PyTorch/ATen + ONNX Runtime/CPUExecutionProvider")
    print(f"- platform sandbox: {sandbox.backend} (available={sandbox.available}, kernel_enforced={sandbox.kernel_enforced})")
    if not sandbox.available:
        raise SystemExit("Experiment 047 requires an available Experiment-043 platform sandbox backend")

    legacy = OUT / "onnxruntime-engine-legacy.json"
    hardened = OUT / "onnxruntime-engine-hardened.json"
    part_a = OUT / "onnxruntime-engine-enforcement-a.json"
    part_b = OUT / "onnxruntime-engine-enforcement-b.json"
    enforcement = OUT / "onnxruntime-engine-enforcement.json"

    run([python, "-m", "experiments.onnxruntime_engine_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.onnxruntime_engine_boundary", "--mode", "hardened", "--output", str(hardened)])

    ids_a = "torch_export_native_inference,onnxruntime_native_inference,cross_engine_equivalence,abstract_prefers_smaller_onnx_choice,onnx_loader_unavailable_selects_torch"
    ids_b = "onnx_artifact_missing_selects_torch,corrupt_onnx_falls_back_torch,cached_torch_beats_acquirable_onnx,untrusted_onnx_filtered,no_engine_available_preworker"
    run([python, "-m", "experiments.onnxruntime_engine_enforcement", "--case-ids", ids_a, "--output", str(part_a)])
    run([python, "-m", "experiments.onnxruntime_engine_enforcement", "--case-ids", ids_b, "--output", str(part_b)])

    raw = CORPUS.read_bytes()
    rows = json.loads(part_a.read_text("utf-8"))["results"] + json.loads(part_b.read_text("utf-8"))["results"]
    report = make_report(rows, raw, partial=False)
    enforcement.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("Experiment 047 targeted tests：11 fresh Python processes", flush=True)
    for item in targeted_047():
        # The dependency-missing regression is intentionally skipped on the real 047 host.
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
        print("历史回归 batch A：141 tests", flush=True); run([python, "-m", "unittest", *batch_a])
        print("历史回归 batch B：196 tests", flush=True); run([python, "-m", "unittest", *batch_b])
        print("Experiment 044 targeted regression：10 fresh processes", flush=True)
        for item in targeted_044(): run([python, "-m", "unittest", item])
        print("Experiment 045 targeted regression：10 fresh processes", flush=True)
        for item in targeted_045(): run([python, "-m", "unittest", item])
        print("Experiment 046 targeted regression：10 fresh processes", flush=True)
        for item in targeted_046(): run([python, "-m", "unittest", item])

    l = json.loads(legacy.read_text("utf-8")); h = json.loads(hardened.read_text("utf-8")); e = json.loads(enforcement.read_text("utf-8"))
    print("\n关键指标对照：")
    print(f"- ONNX-engine-specific legacy：{l['portability_failures']}/{l['adversarial']} portability/fallback 场景失败")
    print(f"- third-party-engine-independent resolver：{h['portability_failures']}/{h['adversarial']} 失败；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']}")
    print(f"- native engine controls：{e['native_engine_controls_passed']}/2")
    print(f"- PyTorch/ATen ↔ ONNX Runtime numeric equivalence：{e['equivalence_probes_passed']}/{e['equivalence_probe_total']}")
    print(f"- automatic engine selection/fallback：{e['automatic_engine_selection_fallbacks']}/5")
    print(f"- untrusted ONNX engine filtering：{e['untrusted_engine_filtering_passed']}/1")
    print(f"- no eligible engine pre-worker rejection：{e['preworker_rejection_passed']}/1")
    print("- external AI API: 0")
    if args.full_regression:
        print("- full regression: 141 + 196 + 10 + 10 + 10 + 11 = 378 executed tests; one additional dependency-missing regression exists for ORT-absent development hosts")
    else:
        print("- Experiment 047 targeted tests: 11/11 expected on an ORT host；完整历史回归使用 --full-regression")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
