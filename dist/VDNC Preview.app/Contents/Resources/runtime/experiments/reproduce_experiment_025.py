"""One-command reproduction for Experiment 025."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-025"


def run(*args: str) -> None:
    cmd = [sys.executable, *args]
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def load(name: str) -> dict:
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    run("-m", "experiments.verifier_profile_boundary", "--mode", "legacy", "--output", str(OUT / "verifier-profile-legacy.json"))
    run("-m", "experiments.verifier_profile_boundary", "--mode", "hardened", "--output", str(OUT / "verifier-profile-hardened.json"))
    run("-m", "experiments.verifier_profile_enforcement", "--output", str(OUT / "verifier-profile-enforcement.json"))
    run("-m", "unittest", "discover", "-s", "tests")

    legacy = load("verifier-profile-legacy.json")
    hardened = load("verifier-profile-hardened.json")
    enforcement = load("verifier-profile-enforcement.json")
    print("\n关键指标对照：")
    print(f"- 旧验证入口：{legacy['unsafe_passes']}/{legacy['adversarial']} verifier 对抗样例错误放行")
    print(f"- Profile 绑定后：{hardened['unsafe_passes']}/{hardened['adversarial']} 错误放行；{hardened['false_rejects']}/{hardened['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enforcement['passed']}/{enforcement['total']} 场景符合预期")
    print(f"- 应在 handler 前拒绝的场景实际 handler 调用：{enforcement['handler_calls_in_pre_handler_rejections']}")
    print(f"- 需要执行 verifier profile 的场景：{enforcement['actual_profile_evaluations']}/{enforcement['expected_profile_evaluations']} 次实际执行")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
