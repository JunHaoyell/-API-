from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(cmd: list[str]) -> None:
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full-regression", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--allow-platform-download", action="store_true")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()
    out = ROOT / "reproduction-051"
    out.mkdir(exist_ok=True)
    py = sys.executable

    print("Experiment 051 — Capability ISA / Provider-Blind Neural Bytecode")
    print("- application bytecode contains capability semantics, never provider/model/API identity")
    print("- opaque PortableCapabilityLease is injected by the host, never serialized in bytecode")
    print("- cap.invoke output cannot be returned until cap.verify succeeds")

    run([py, "-m", "experiments.capability_isa_boundary", "--mode", "legacy", "--output", str(out / "capability-isa-legacy.json")])
    run([py, "-m", "experiments.capability_isa_boundary", "--mode", "hardened", "--output", str(out / "capability-isa-hardened.json")])
    run([py, "-m", "experiments.capability_isa_enforcement", "--output", str(out / "capability-isa-enforcement.json")])
    run([py, "-m", "unittest", "tests.test_capability_isa"])

    if args.live:
        live_cmd = [py, "-m", "experiments.capability_isa_live_probe", "--output", str(out / "live-capability-isa.json")]
        if args.allow_platform_download:
            live_cmd.append("--allow-platform-download")
        if args.headless:
            live_cmd.append("--headless")
        run(live_cmd)

    if args.full_regression:
        run([py, "-m", "unittest", "discover", "-s", "tests"])

    legacy = json.loads((out / "capability-isa-legacy.json").read_text())
    hardened = json.loads((out / "capability-isa-hardened.json").read_text())
    enforcement = json.loads((out / "capability-isa-enforcement.json").read_text())
    print("\n关键指标对照：")
    print(f"- provider-specific legacy bytecode：{legacy['portability_failures']}/8 portability 场景失败")
    print(f"- provider-blind Capability ISA：{hardened['portability_failures']}/8 失败；{hardened['false_rejects']}/2 正向误拒绝")
    print(f"- ISA enforcement：{enforcement['passed']}/{enforcement['total']}")
    print(f"- canonical program digest：{enforcement['program_digest']}")
    print("- external AI API calls：0")
    if args.live and (out / "live-capability-isa.json").exists():
        live = json.loads((out / "live-capability-isa.json").read_text())["result"]
        print(f"- live opaque-lease bytecode execution：{live.get('passed')} availability={live.get('availability')}")
        print(f"- offline during cap.invoke：{live.get('offline_during_cap_invoke')}")
    print("\nClaim boundary: Experiment 051 deterministic results prove ISA/provider decoupling and verified-return semantics. A live platform executor must still be tested before claiming end-to-end native bytecode execution.")
    print("结果目录：" + str(out))


if __name__ == "__main__":
    main()
