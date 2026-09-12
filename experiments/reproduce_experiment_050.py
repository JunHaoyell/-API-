from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-050"


def run(cmd: list[str], *, allow_failure: bool = False) -> int:
    print("运行：" + " ".join(cmd), flush=True)
    completed = subprocess.run(cmd, cwd=ROOT, check=False)
    if completed.returncode != 0 and not allow_failure:
        raise SystemExit(completed.returncode)
    return completed.returncode


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-platform-download", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--skip-live-host-probe", action="store_true")
    ap.add_argument("--full-regression", action="store_true")
    ap.add_argument("--compare-record", action="append", default=[], help="Additional Experiment 050 live host record JSON from another OS")
    args = ap.parse_args()

    OUT.mkdir(exist_ok=True)
    python = sys.executable
    legacy = OUT / "cross-platform-legacy.json"
    hardened = OUT / "cross-platform-hardened.json"
    enforcement = OUT / "cross-platform-enforcement.json"
    host_record = OUT / "host-record.json"

    print("Experiment 050 R3 — Cross-Platform Capability Portability / Provisioning + Correct Apple SDK-Ladder Probe")
    print("- one provider/OS/model-blind capability request")
    print("- platform-specific evidence remains inside VM audit boundary")
    print("- application receives only PortableCapabilityLease")
    print("- live cross-platform claim requires >=2 distinct OS host records")

    run([python, "-m", "experiments.cross_platform_capability_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.cross_platform_capability_boundary", "--mode", "hardened", "--output", str(hardened)])
    run([python, "-m", "experiments.cross_platform_capability_enforcement", "--output", str(enforcement)])
    run([python, "-m", "unittest", "tests.test_cross_platform_capability_portability", "tests.test_cross_platform_host_observability"])

    if not args.skip_live_host_probe:
        cmd = [python, "-m", "experiments.cross_platform_host_probe", "--output", str(host_record)]
        if args.allow_platform_download:
            cmd.append("--allow-platform-download")
        if args.headless:
            cmd.append("--headless")
        run(cmd)

    if args.compare_record and host_record.exists():
        comparison = OUT / "live-cross-platform-comparison.json"
        cmd = [python, "-m", "experiments.cross_platform_live_compare", str(host_record), *args.compare_record, "--output", str(comparison)]
        run(cmd, allow_failure=True)

    if args.full_regression:
        print("\n运行 047-050 targeted regression...", flush=True)
        run([python, "-m", "unittest",
             "tests.test_onnxruntime_engine",
             "tests.test_browser_opfs_runtime",
             "tests.test_native_capability_vm",
             "tests.test_cross_platform_capability_portability"])

    l = json.loads(legacy.read_text("utf-8"))
    h = json.loads(hardened.read_text("utf-8"))
    e = json.loads(enforcement.read_text("utf-8"))
    print("\n关键指标对照：")
    print(f"- OS/provider-specific legacy：{l['portability_failures']}/{l['adversarial']} portability 场景失败")
    print(f"- portable capability contract：{h['portability_failures']}/{h['adversarial']} 失败；{h['false_rejects']}/{h['positive_controls']} 正向误拒绝")
    print(f"- portability enforcement：{e['passed']}/{e['total']}")
    print(f"- provider-blind public lease：{e['provider_blind_public_lease']}/1")
    print(f"- Windows provider replacement portability：{e['provider_replacement_portability']}/1")
    print(f"- cross-backend public schema stability：{e['cross_platform_schema_stability']}/1")
    print(f"- no conformant backend pre-execution rejection：{e['preexecution_rejection']}/1")

    if host_record.exists():
        r = json.loads(host_record.read_text("utf-8"))
        print("\n当前机器 live host record：")
        print(f"- OS family：{r['host']['os_family']}")
        print(f"- contract digest：{r['contract_digest']}")
        print(f"- live semantic conformance：{r['conformance_passed']}")
        for b in r.get("backends", []):
            extra = f" provisioning={b.get('provisioning_state')}" if b.get("backend_family") == "chrome-language-model" else ""
            print(f"- {b['backend_family']}：observation={b.get('observation_status')} availability={b['availability']}{extra} challenge={b['live_challenge_passed']} rejection={b.get('rejection_reason')}")
        apple_raw = r.get("raw", {}).get("apple", {})
        if r.get("host", {}).get("os_family") == "macos":
            print(f"- Apple probe stage：{apple_raw.get('probe_stage')} reason={apple_raw.get('reason')}")

    print("\nFreeze boundary: deterministic portability is not cross-platform empirical proof.")
    print("Experiment 050 may be frozen only after >=2 distinct OS-family host records pass the same contract digest + semantic profile live challenge.")
    print(f"结果目录：{OUT}")


if __name__ == "__main__":
    main()
