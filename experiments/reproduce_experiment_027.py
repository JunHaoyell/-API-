"""One-command reproduction for Experiment 027."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-027"


def run(*args: str) -> None:
    cmd = [sys.executable, *args]
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def load(name: str) -> dict:
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    run("-m", "experiments.verified_acquisition_boundary", "--mode", "legacy", "--output", str(OUT / "verified-acquisition-legacy.json"))
    run("-m", "experiments.verified_acquisition_boundary", "--mode", "hardened", "--output", str(OUT / "verified-acquisition-hardened.json"))
    run("-m", "experiments.verified_acquisition_enforcement", "--output", str(OUT / "verified-acquisition-enforcement.json"))
    run("-m", "unittest", "discover", "-s", "tests")

    legacy = load("verified-acquisition-legacy.json")
    hardened = load("verified-acquisition-hardened.json")
    enforcement = load("verified-acquisition-enforcement.json")
    print("\n关键指标对照：")
    print(f"- 直接写可执行缓存的 naive acquisition：{legacy['unsafe_passes']}/{legacy['adversarial']} 对抗场景违反安全不变量")
    print(f"- staging + verified atomic commit：{hardened['unsafe_passes']}/{hardened['adversarial']} 违反安全不变量；{hardened['false_rejects']}/{hardened['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enforcement['passed']}/{enforcement['total']} 场景符合预期")
    print(f"- 应在 loader 前停止的场景实际 loader 调用：{enforcement['loader_calls_in_rejected_cases']}")
    print(f"- acquisition 次数：{enforcement['actual_acquisitions']}/{enforcement['expected_acquisitions']}")
    print(f"- atomic commit 次数：{enforcement['actual_commits']}/{enforcement['expected_commits']}")
    print(f"- 所有场景结束后的 staging 残留：{enforcement['staging_entries_after_all_cases']}")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
