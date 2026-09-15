"""One-command reproduction for Experiment 026."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-026"


def run(*args: str) -> None:
    cmd = [sys.executable, *args]
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def load(name: str) -> dict:
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    run("-m", "experiments.artifact_identity_binding", "--mode", "legacy", "--output", str(OUT / "artifact-identity-legacy.json"))
    run("-m", "experiments.artifact_identity_binding", "--mode", "hardened", "--output", str(OUT / "artifact-identity-hardened.json"))
    run("-m", "experiments.artifact_identity_enforcement", "--output", str(OUT / "artifact-identity-enforcement.json"))
    run("-m", "unittest", "discover", "-s", "tests")

    legacy = load("artifact-identity-legacy.json")
    hardened = load("artifact-identity-hardened.json")
    enforcement = load("artifact-identity-enforcement.json")
    print("\n关键指标对照：")
    print(f"- 025 旧边界：{legacy['unsafe_passes']}/{legacy['adversarial']} artifact/implementation 对抗样例错误放行")
    print(f"- Implementation Manifest + byte binding 后：{hardened['unsafe_passes']}/{hardened['adversarial']} 错误放行；{hardened['false_rejects']}/{hardened['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enforcement['passed']}/{enforcement['total']} 场景符合预期")
    print(f"- 应在 artifact loader 前拒绝的场景实际 loader 调用：{enforcement['loader_calls_in_pre_loader_rejections']}")
    print(f"- 需要真正执行 artifact snapshot 的场景：{enforcement['actual_artifact_loader_executions']}/{enforcement['expected_artifact_loader_executions']} 次 loader 执行")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
