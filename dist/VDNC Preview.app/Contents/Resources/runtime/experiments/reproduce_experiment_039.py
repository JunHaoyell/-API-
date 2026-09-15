from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-039"


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=ROOT)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    python = sys.executable
    legacy = OUT / "device-resource-legacy.json"
    hardened = OUT / "device-resource-hardened.json"
    enforcement = OUT / "device-resource-enforcement.json"
    local = OUT / "local-device-resolution.json"

    run([python, "-m", "experiments.device_resource_boundary", "--mode", "legacy", "--output", str(legacy)])
    run([python, "-m", "experiments.device_resource_boundary", "--mode", "hardened", "--output", str(hardened)])
    run([python, "-m", "experiments.device_resource_enforcement", "--output", str(enforcement)])
    run([python, "-m", "experiments.local_device_resolution", "--output", str(local)])
    run([python, "-m", "unittest", "discover", "-s", "tests"])

    l = json.loads(legacy.read_text())
    h = json.loads(hardened.read_text())
    e = json.loads(enforcement.read_text())
    d = json.loads(local.read_text())
    print("\n关键指标对照：")
    print(f"- resource-unaware resolver：{l['unsafe_passes']}/{l['adversarial']} 对抗场景违反设备/资源解析不变量")
    print(f"- signed Resource Profile + Device Profile：{h['unsafe_passes']}/{h['adversarial']} 违反安全不变量；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(f"- 资源不兼容自动降级：{e['automatic_downgrade_successes']}/{e['automatic_downgrade_cases']}")
    print(f"- signed resource filtering：{e['resource_filter_passed']}/{e['resource_filter_cases']}")
    print(f"- 执行前资源变化/无候选场景实际 loader 调用：{e['loader_calls_in_pre_loader_nonexecution_cases']}")
    print(f"- 本机 Device Profile 动态探测：selected={d['selected']}，oversized_rejected={d['oversized_rejected']}")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
