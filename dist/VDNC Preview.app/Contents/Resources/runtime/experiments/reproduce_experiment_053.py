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
    parser = argparse.ArgumentParser(); parser.add_argument("--full-regression", action="store_true"); parser.add_argument("--live", action="store_true"); parser.add_argument("--allow-platform-download", action="store_true"); parser.add_argument("--headless", action="store_true"); args = parser.parse_args()
    output = ROOT / "reproduction-053"; output.mkdir(exist_ok=True); python = sys.executable
    print("Experiment 053 — Verification-Gated Branch Join / Failure-Isolated Fan-In")
    print("- cap.join accepts only distinct VERIFIED source registers")
    print("- a failed branch prevents join and downstream neural invocation")
    print("- successful branch evidence survives as digests; failed raw values remain private")
    print("- v0.2 bytecode and its canonical digest remain compatible")
    run([python, "-m", "experiments.branch_dataflow_boundary", "--mode", "legacy", "--output", str(output / "branch-legacy.json")])
    run([python, "-m", "experiments.branch_dataflow_boundary", "--mode", "hardened", "--output", str(output / "branch-hardened.json")])
    run([python, "-m", "experiments.branch_dataflow_enforcement", "--output", str(output / "branch-enforcement.json")])
    run([python, "-m", "unittest", "tests.test_branch_dataflow", "tests.test_capability_dataflow"])
    if args.live:
        command = [python, "-m", "experiments.branch_dataflow_live_probe", "--output", str(output / "live-branch-dataflow.json")]
        if args.allow_platform_download: command.append("--allow-platform-download")
        if args.headless: command.append("--headless")
        run(command)
    if args.full_regression:
        run([python, "-m", "unittest", "discover", "-s", "tests"])
    legacy = json.loads((output / "branch-legacy.json").read_text())
    hardened = json.loads((output / "branch-hardened.json").read_text())
    enforcement = json.loads((output / "branch-enforcement.json").read_text())
    print("\n关键指标对照：")
    print(f"- register-presence baseline：{legacy['boundary_failures']}/8 adversarial failures")
    print(f"- verification-gated cap.join：{hardened['boundary_failures']}/8 failures；{hardened['false_rejects']}/2 false rejects")
    print(f"- branch enforcement：{enforcement['passed']}/{enforcement['total']}")
    print(f"- canonical v0.3 program digest：{enforcement['program_digest']}")
    print("- external AI API calls：0")
    live_passed = False
    if args.live and (output / "live-branch-dataflow.json").exists():
        live = json.loads((output / "live-branch-dataflow.json").read_text())["result"]
        live_passed = bool(live.get("passed"))
        print(f"- live three-session branch join：{live.get('passed')} availability={live.get('availability')}")
        print(f"- offline readiness challenge：{live.get('offline_readiness_challenge')}")
        print(f"- offline during all cap.invoke：{live.get('offline_during_all_cap_invokes')}")
        print(f"- invoke stages：{live.get('capability_invoke_stages')}")
    if live_passed:
        print("\nClaim boundary: verified sequential branch fan-in executed through three independent local browser sessions on one target host. Browser-context offline evidence is not packet-level attestation or parallel scheduling proof.")
    else:
        print("\nClaim boundary: deterministic VM proof for sequential branching DAG semantics, verified fan-in, and failure evidence. Live mode must pass before claiming three-session browser execution.")
    print("结果目录：" + str(output))


if __name__ == "__main__":
    main()
