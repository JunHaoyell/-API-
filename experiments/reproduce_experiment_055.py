from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True); subprocess.run(command, cwd=ROOT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(); parser.add_argument("--full-regression", action="store_true"); parser.add_argument("--live", action="store_true"); parser.add_argument("--allow-platform-download", action="store_true"); parser.add_argument("--headless", action="store_true"); args = parser.parse_args()
    output = ROOT / "reproduction-055"; output.mkdir(exist_ok=True); python = sys.executable
    print("Experiment 055 — Deadline-Fenced Parallel Groups / Late-Result Isolation")
    print("- a deadline seals the parallel execution epoch")
    print("- a timed-out group commits no branch, including siblings that completed")
    print("- late host completions cannot mutate VM evidence or trigger downstream work")
    print("- already-running model computation is not claimed to be rolled back")
    run([python, "-m", "experiments.deadline_dataflow_boundary", "--mode", "legacy", "--output", str(output / "deadline-legacy.json")])
    run([python, "-m", "experiments.deadline_dataflow_boundary", "--mode", "hardened", "--output", str(output / "deadline-hardened.json")])
    run([python, "-m", "experiments.deadline_dataflow_enforcement", "--output", str(output / "deadline-enforcement.json")])
    run([python, "-m", "unittest", "tests.test_deadline_dataflow", "tests.test_parallel_dataflow", "tests.test_branch_dataflow", "tests.test_capability_dataflow"])
    if args.live:
        command = [python, "-m", "experiments.deadline_dataflow_live_probe", "--output", str(output / "live-deadline-dataflow.json")]
        if args.allow_platform_download: command.append("--allow-platform-download")
        if args.headless: command.append("--headless")
        run(command)
    if args.full_regression: run([python, "-m", "unittest", "discover", "-s", "tests"])
    legacy = json.loads((output / "deadline-legacy.json").read_text()); hardened = json.loads((output / "deadline-hardened.json").read_text()); enforcement = json.loads((output / "deadline-enforcement.json").read_text())
    print("\n关键指标对照：")
    print(f"- unbounded/stale-result baseline：{legacy['boundary_failures']}/8 adversarial failures")
    print(f"- deadline-fenced parallel group：{hardened['boundary_failures']}/8 failures；{hardened['false_rejects']}/2 false rejects")
    print(f"- deadline enforcement：{enforcement['passed']}/{enforcement['total']}")
    print(f"- canonical v0.5 program digest：{enforcement['program_digest']}")
    print("- external AI API calls：0")
    live_passed = False
    if args.live and (output / "live-deadline-dataflow.json").exists():
        live = json.loads((output / "live-deadline-dataflow.json").read_text())["result"]; live_passed = bool(live.get("passed"))
        print(f"- live deadline-aware branch group：{live.get('passed')} availability={live.get('availability')}")
        print(f"- deadline adapter used：{live.get('deadline_adapter_used')}")
        print(f"- branch overlap observed：{live.get('branch_overlap_observed')}")
        forced = live.get("forced_timeout_probe", {})
        print(f"- forced 1ms timeout：{forced.get('passed')} elapsed_ms={forced.get('elapsed_ms')} consumer_invocations={forced.get('consumer_invocations')}")
    if live_passed:
        print("\nClaim boundary: deadline-aware atomic branches ran through independent local browser sessions on one target host. The successful live control did not force a platform prompt timeout; hard cancellation is not claimed.")
    else:
        print("\nClaim boundary: deterministic proof of deadline sealing and late-result isolation. Live mode must pass before claiming deadline-aware browser adapter execution.")
    print("结果目录：" + str(output))


if __name__ == "__main__":
    main()
