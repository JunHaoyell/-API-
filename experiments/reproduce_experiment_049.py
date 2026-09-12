from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-049"


def run(cmd: list[str]) -> None:
    print("运行：" + " ".join(cmd), flush=True)
    completed = subprocess.run(cmd, cwd=ROOT, check=False)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-platform-download", action="store_true", help="Allow Chrome's platform-managed model provisioning when availability is downloadable/downloading")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--skip-native-probe", action="store_true")
    ap.add_argument("--full-regression", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    python = sys.executable

    print("Experiment 049 — Native Capability Discovery / Attestation / Negotiated Binding")
    print("- application contract: provider/model blind")
    print("- evidence sources: trusted platform adapters + live probe nonce + challenge")
    print("- binding: opaque provider handle after verification only")
    print("- remote AI API required by core experiment: 0")

    legacy = OUT / "native-capability-legacy.json"
    hardened = OUT / "native-capability-hardened.json"
    enforcement = OUT / "native-capability-enforcement.json"
    live = OUT / "native-platform-probe.json"

    run([python, "-m", "experiments.native_capability_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.native_capability_boundary", "--mode", "hardened", "--output", str(hardened)])
    run([python, "-m", "experiments.native_capability_enforcement", "--output", str(enforcement)])
    run([python, "-m", "unittest", "tests.test_native_capability_vm"])

    if not args.skip_native_probe:
        cmd = [python, "-m", "experiments.native_platform_probe", "--output", str(live)]
        if args.allow_platform_download:
            cmd.append("--allow-platform-download")
        if args.headless:
            cmd.append("--headless")
        run(cmd)

    if args.full_regression:
        print("\n运行 047-049 targeted regression...", flush=True)
        run([python, "-m", "unittest", "tests.test_onnxruntime_engine", "tests.test_browser_opfs_runtime", "tests.test_native_capability_vm"])

    l = json.loads(legacy.read_text("utf-8"))
    h = json.loads(hardened.read_text("utf-8"))
    e = json.loads(enforcement.read_text("utf-8"))
    print("\n关键指标对照：")
    print(f"- provider-specific legacy：{l['capability_failures']}/{l['adversarial']} adversarial 场景失败")
    print(f"- verification-driven attestation：{h['capability_failures']}/{h['adversarial']} 失败；{h['false_rejects']}/{h['positive_controls']} 正向误拒绝")
    print(f"- negotiation / binding enforcement：{e['passed']}/{e['total']}")
    print(f"- verification filters：{e['verification_filters_passed']}/7")
    print(f"- pre-bind rejection：{e['prebind_rejection_passed']}/1")

    if live.exists():
        p = json.loads(live.read_text("utf-8"))
        b = p.get("browser", {})
        a = p.get("apple", {})
        print("\n目标宿主 native probe：")
        print(f"- Chromium probe available：{b.get('available', False)}")
        print(f"- Chrome LanguageModel availability：{b.get('discovery', {}).get('chromeLanguageModel', {}).get('availability', 'not_probed')}")
        print(f"- Chrome offline challenge：{b.get('offline_challenge_passed', False)}")
        print(f"- WebNN present/context：{b.get('discovery', {}).get('webnn', {}).get('apiPresent', False)}/{b.get('discovery', {}).get('webnn', {}).get('contextCreated', False)}")
        print(f"- Apple probe available：{a.get('available', False)}")
        print(f"- Apple SystemLanguageModel availability：{a.get('probe', {}).get('availability', 'not_probed')}")
        print(f"- Apple live challenge：{a.get('probe', {}).get('challenge_passed', False)}")
        if b.get("discovery", {}).get("chromeLanguageModel", {}).get("availability") in {"downloadable", "downloading"} and not args.allow_platform_download:
            print("- Chrome is provisionable but not bound: rerun with --allow-platform-download to let the browser-managed model become ready via a real user-activation click.")

    print("\nClaim boundary: Experiment 049 attestation is a VM evidence record, not TPM/Secure-Enclave remote attestation or packet-level proof.")
    print(f"结果目录：{OUT}")


if __name__ == "__main__":
    main()
