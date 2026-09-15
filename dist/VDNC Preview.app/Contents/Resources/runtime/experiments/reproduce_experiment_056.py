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
    output = ROOT / "reproduction-056"
    output.mkdir(exist_ok=True)
    python = sys.executable

    print("Experiment 056 — Unified Native / Signed-Managed Capability Binding")
    print("- cap.bind resolves inside the trusted host; external leases are optional")
    print("- verified native execution is preferred when available")
    print("- signed, semantic-attested artifacts are acquired and executed as fallback")
    print("- provider, model, backend and implementation identity stay outside bytecode/results")

    run([python, "-m", "experiments.unified_capability_boundary", "--mode", "legacy", "--output", str(output / "unified-legacy.json")])
    run([python, "-m", "experiments.unified_capability_boundary", "--mode", "hardened", "--output", str(output / "unified-hardened.json")])
    run([python, "-m", "experiments.unified_capability_enforcement", "--output", str(output / "unified-enforcement.json")])
    run([python, "-m", "unittest", "tests.test_unified_capability", "tests.test_capability_dataflow", "tests.test_capability_resolution", "tests.test_cross_platform_capability_portability"])
    if args.full_regression:
        run([python, "-m", "unittest", "discover", "-s", "tests"])

    legacy = json.loads((output / "unified-legacy.json").read_text())
    hardened = json.loads((output / "unified-hardened.json").read_text())
    enforcement = json.loads((output / "unified-enforcement.json").read_text())
    print("\n关键指标对照：")
    print(f"- application-owned binding baseline：{legacy['boundary_failures']}/8 adversarial failures")
    print(f"- verified unified host：{hardened['boundary_failures']}/8 failures；{hardened['false_rejects']}/2 false rejects")
    print(f"- unified enforcement：{enforcement['passed']}/{enforcement['total']}")
    print(f"- identical native/managed program digest：{enforcement['program_digest']}")
    print(f"- identical execution graph digest：{enforcement['execution_graph_digest']}")
    print("- external AI API calls：0")
    print("\nClaim boundary: deterministic end-to-end unification of verified native and signed/acquirable managed routes. Real target-platform switching through one unified host remains a later live gate.")
    print("结果目录：" + str(output))


if __name__ == "__main__":
    main()
