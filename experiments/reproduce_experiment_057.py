from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-regression", action="store_true")
    args = parser.parse_args()
    output = ROOT / "reproduction-057"
    output.mkdir(exist_ok=True)
    python = sys.executable
    print("Experiment 057 — Real ONNX Runtime Through Unified Capability Lease")
    print("- empty persistent cache: exact signed artifact acquired once")
    print("- real ONNX Runtime inference runs in the target OS sandbox")
    print("- rebuilt VM with no artifact source executes the same bytecode offline")
    run([python, "-m", "experiments.unified_onnx_probe", "--output", str(output / "unified-onnx-live.json")])
    run([python, "-m", "unittest", "tests.test_unified_onnx_probe", "tests.test_unified_capability"])
    if args.full_regression:
        run([python, "-m", "unittest", "discover", "-s", "tests", "-q"])
    evidence = json.loads((output / "unified-onnx-live.json").read_text())
    print("\n关键证据：")
    print(f"- real ONNX cold/warm path：{evidence['passed']}")
    print(f"- cold acquisition/source/commit：{evidence['cold_acquisition_calls']}/{evidence['cold_source_opens']}/{evidence['cold_artifact_commits']}")
    print(f"- warm acquisition/source：{evidence['warm_acquisition_calls']}/{evidence['warm_source_opens']}")
    print(f"- OS sandbox：{evidence['cold_worker']['platform_sandbox_backend']}")
    print(f"- program digest：{evidence['program_digest']}")
    print(f"- external AI API calls：{evidence['external_ai_api_calls']}")
    print("\nClaim boundary: one real signed ONNX managed route through the unified lease; native platform route switching remains unproven live.")
    print("结果目录：" + str(output))


if __name__ == "__main__":
    main()
