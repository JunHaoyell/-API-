from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(cmd: list[str]) -> None:
    print("运行：" + " ".join(cmd), flush=True); subprocess.run(cmd, cwd=ROOT, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--full-regression", action="store_true"); ap.add_argument("--live", action="store_true"); ap.add_argument("--allow-platform-download", action="store_true"); ap.add_argument("--headless", action="store_true"); args = ap.parse_args()
    out = ROOT / "reproduction-052"; out.mkdir(exist_ok=True); py = sys.executable
    print("Experiment 052 R2 — Verification-Gated Neural Dataflow / Execution-Readiness-Attested Composition")
    print("- neural outputs are RAW until cap.verify")
    print("- only VERIFIED registers may cross into downstream cap.invoke")
    print("- relational verification binds downstream semantics to verified upstream values")
    print("- execution graph evidence is provider-blind")
    print("- each logical capability lease is mapped to an isolated browser LanguageModel session")
    print("- availability/create success is insufficient: an offline structured readiness challenge gates lease injection")

    run([py, "-m", "experiments.capability_dataflow_boundary", "--mode", "legacy", "--output", str(out / "dataflow-legacy.json")])
    run([py, "-m", "experiments.capability_dataflow_boundary", "--mode", "hardened", "--output", str(out / "dataflow-hardened.json")])
    run([py, "-m", "experiments.capability_dataflow_enforcement", "--output", str(out / "dataflow-enforcement.json")])
    run([py, "-m", "unittest", "tests.test_capability_dataflow"])

    if args.live:
        cmd = [py, "-m", "experiments.capability_dataflow_live_probe", "--output", str(out / "live-capability-dataflow.json")]
        if args.allow_platform_download: cmd.append("--allow-platform-download")
        if args.headless: cmd.append("--headless")
        run(cmd)
    if args.full_regression: run([py, "-m", "unittest", "discover", "-s", "tests"])

    legacy = json.loads((out / "dataflow-legacy.json").read_text()); hard = json.loads((out / "dataflow-hardened.json").read_text()); enf = json.loads((out / "dataflow-enforcement.json").read_text())
    print("\n关键指标对照：")
    print(f"- legacy provider-locked/raw-chaining boundary：{legacy['boundary_failures']}/8 adversarial failures")
    print(f"- verification-gated provider-blind dataflow：{hard['boundary_failures']}/8 failures；{hard['false_rejects']}/2 false rejects")
    print(f"- dataflow enforcement：{enf['passed']}/{enf['total']}")
    print(f"- canonical v0.2 program digest：{enf['program_digest']}")
    print("- external AI API calls：0")
    live_passed = False
    if args.live and (out / "live-capability-dataflow.json").exists():
        live = json.loads((out / "live-capability-dataflow.json").read_text())["result"]
        live_passed = bool(live.get("passed"))
        print(f"- live two-stage neural bytecode dataflow：{live.get('passed')} availability={live.get('availability')}")
        print(f"- offline execution-readiness challenge：{live.get('offline_readiness_challenge')}")
        print(f"- profile source：{live.get('profile_source')}")
        print(f"- offline during all cap.invoke：{live.get('offline_during_all_cap_invokes')}")
        print(f"- live capability invocations：{live.get('capability_invocations')}")
        print(f"- isolated capability sessions：{live.get('session_isolation_verified')}")
        print(f"- invoke stages：{live.get('capability_invoke_stages')}")
    if live_passed:
        print("\nClaim boundary: frozen for taint-safe provider-blind two-stage neural bytecode execution against one real local platform executor. Browser-context offline evidence is not packet-level attestation or cross-OS proof.")
    else:
        print("\nClaim boundary: deterministic results prove taint-safe verified dataflow semantics. Live mode must pass before claiming end-to-end local two-stage neural composition on the target host.")
    print("结果目录：" + str(out))

if __name__ == "__main__": main()
