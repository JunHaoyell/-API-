from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from experiments.browser_opfs_fixture import find_browser_executable, model_descriptor, ort_web_package_version

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-048"


def run(cmd: list[str], *, env: dict[str, str] | None = None) -> None:
    print("运行：" + " ".join(cmd), flush=True)
    completed = subprocess.run(cmd, cwd=ROOT, check=False, env=env)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-regression", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    python = sys.executable

    try:
        import torch
        import playwright
    except Exception:
        print("环境预检失败：Experiment 048 需要 torch + playwright；请先运行 python3 -m pip install -r requirements-048.txt")
        raise

    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        raise SystemExit("Experiment 048 requires Node.js + npm")
    version = ort_web_package_version()
    if version != "1.29.0":
        raise SystemExit(
            f"Experiment 048 requires onnxruntime-web 1.29.0, got {version!r}. "
            "Run: npm install --prefix browser/experiment048"
        )
    browser = find_browser_executable()
    if not browser:
        raise SystemExit("No Chrome/Chromium/Edge executable found. Set EXP048_BROWSER to the browser executable.")

    descriptor = model_descriptor()
    print("环境预检：")
    print(f"- Python: {sys.version.split()[0]}")
    print(f"- PyTorch: {torch.__version__}")
    print(f"- Node: {subprocess.check_output([node, '--version'], text=True).strip()}")
    print(f"- ONNX Runtime Web: {version}")
    print(f"- Browser executable: {browser}")
    print(f"- ONNX artifact bytes: {descriptor['modelSize']}")
    print(f"- ONNX artifact SHA-256: {descriptor['modelSha256']}")
    print("- browser runtime family: ONNX Runtime Web/WASM")
    print("- persistent model storage: Origin Private File System (OPFS)")
    print("- remote AI inference endpoint: none")

    legacy = OUT / "browser-opfs-legacy.json"
    hardened = OUT / "browser-opfs-hardened.json"
    enforcement = OUT / "browser-opfs-enforcement.json"

    run([python, "-m", "experiments.browser_opfs_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.browser_opfs_boundary", "--mode", "hardened", "--output", str(hardened)])
    run([python, "-m", "experiments.browser_opfs_enforcement", "--output", str(enforcement)])
    run([python, "-m", "unittest", "tests.test_browser_opfs_runtime"])

    if args.full_regression:
        print("\n运行 Experiment 047 + historical full regression...", flush=True)
        run([python, "-m", "experiments.reproduce_experiment_047", "--full-regression"])

    l = json.loads(legacy.read_text("utf-8"))
    h = json.loads(hardened.read_text("utf-8"))
    e = json.loads(enforcement.read_text("utf-8"))
    print("\n关键指标对照：")
    print(f"- browser legacy：{l['browser_delivery_failures']}/{l['adversarial']} adversarial 场景失败")
    print(f"- OPFS + content verification：{h['browser_delivery_failures']}/{h['adversarial']} 失败；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- real Chromium enforcement：{e['passed']}/{e['total']}")
    print(f"- cold automatic model acquisition：{e['cold_acquisition_passed']}/1")
    print(f"- warm restart zero model fetch / source unavailable：{e['warm_no_model_fetch_passed']}/2")
    print(f"- cache repair：{e['repair_passed']}/1")
    print(f"- integrity fail-closed：{e['integrity_fail_closed_passed']}/3")
    print(f"- browser-local ONNX Runtime Web inference：{e['local_inference_passed']}/2")
    print(f"- remote AI API calls == 0：{e['remote_ai_api_zero_passed']}/1")
    print("- manual model file picker: 0")
    print("- model is still transferred as static bytes on cold start; 'zero-click' does not mean 'zero network bytes'")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
