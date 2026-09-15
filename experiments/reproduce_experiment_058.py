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
    parser.add_argument("--allow-platform-download", action="store_true")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    output = ROOT / "reproduction-058"
    output.mkdir(exist_ok=True)
    python = sys.executable
    print("Experiment 058 — Live Same-Semantics Native / Managed Switching")
    print("- Chrome local language model and signed tiny MLP classify the same 8 frozen phrases")
    print("- the same cap.bind program, output verifier, and public graph are used on both routes")
    command = [python, "-m", "experiments.unified_sentiment_live_probe", "--output", str(output / "unified-sentiment-live.json")]
    if args.allow_platform_download:
        command.append("--allow-platform-download")
    if args.headless:
        command.append("--headless")
    run(command)
    run([python, "-m", "unittest", "tests.test_unified_sentiment", "tests.test_unified_capability", "tests.test_unified_onnx_probe"])
    if args.full_regression:
        run([python, "-m", "unittest", "discover", "-s", "tests", "-q"])
    evidence = json.loads((output / "unified-sentiment-live.json").read_text())["result"]
    integration = evidence["integration"]
    print("\n关键证据：")
    print(f"- Chrome offline challenge：{evidence['readiness']['passed']}")
    print(f"- Chrome native：{evidence['eval_passed']}/{evidence['eval_total']}")
    print(f"- signed managed：{sum(row['passed'] for row in integration['managed_eval_rows'])}/{len(integration['managed_eval_rows'])}")
    print(f"- same bytecode/graph/verification chain：{integration['same_program_and_graph_for_all_cases']}")
    print(f"- managed cold acquisition/commit/HTTP：{integration['managed_artifact_acquisitions']}/{integration['managed_artifact_commits']}/{integration['managed_http_requests']}")
    print(f"- external page requests：{evidence['external_page_request_count']}")
    print(f"- external AI API calls：{evidence['external_ai_api_calls']}")
    print("\nClaim boundary: one target Mac, eight short English sentiment phrases, browser-context offline Chrome execution and signed local MLP acquisition. This is not broad semantic equivalence or cross-OS portability.")
    print("结果目录：" + str(output))


if __name__ == "__main__":
    main()
