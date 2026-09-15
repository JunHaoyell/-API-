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
    output = ROOT / "reproduction-059"
    output.mkdir(exist_ok=True)
    python = sys.executable
    print("Experiment 059 — Cross-Route Consensus for Unknown Inputs")
    print("- one native platform route and one signed managed route must independently agree")
    print("- case-specific expected answers are absent from Capability ISA bytecode")
    command = [python, "-m", "experiments.consensus_sentiment_live_probe", "--output", str(output / "consensus-sentiment-live.json")]
    if args.allow_platform_download:
        command.append("--allow-platform-download")
    if args.headless:
        command.append("--headless")
    run(command)
    run([python, "-m", "unittest", "tests.test_consensus_invocation", "tests.test_consensus_sentiment"])
    if args.full_regression:
        run([python, "-m", "unittest", "discover", "-s", "tests", "-q"])
    evidence = json.loads((output / "consensus-sentiment-live.json").read_text())["result"]
    integration = evidence["integration"]
    print("\n关键证据：")
    print(f"- exact-novel inputs：{integration['novel_inputs_absent_from_training_and_frozen_eval']}")
    print(f"- consensus：{integration['consensus_passed']}/{integration['consensus_total']}")
    print(f"- disagreement rejected：{integration['disagreement_negative_control']['rejected']}")
    print(f"- single route rejected：{integration['single_route_negative_control']['rejected']}")
    print(f"- external page requests：{evidence['external_page_request_count']}")
    print(f"- external AI API calls：{evidence['external_ai_api_calls']}")
    print("\nClaim boundary: cross-route agreement reduces acceptance of route-specific errors; it does not prove truth or independence, and correlated errors can still pass.")
    print("结果目录：" + str(output))


if __name__ == "__main__":
    main()
