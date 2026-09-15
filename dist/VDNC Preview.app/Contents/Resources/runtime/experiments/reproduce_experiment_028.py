"""One-command reproduction for Experiment 028."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-028"


def run(*args: str) -> None:
    cmd = [sys.executable, *args]
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def load(name: str) -> dict:
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    run("-m", "experiments.resumable_chunk_boundary", "--mode", "legacy", "--output", str(OUT / "resumable-chunk-legacy.json"))
    run("-m", "experiments.resumable_chunk_boundary", "--mode", "hardened", "--output", str(OUT / "resumable-chunk-hardened.json"))
    run("-m", "experiments.resumable_chunk_enforcement", "--output", str(OUT / "resumable-chunk-enforcement.json"))
    run("-m", "unittest", "discover", "-s", "tests")

    legacy = load("resumable-chunk-legacy.json")
    hardened = load("resumable-chunk-hardened.json")
    enforcement = load("resumable-chunk-enforcement.json")
    print("\n关键指标对照：")
    print(f"- byte-offset-only resume：{legacy['unsafe_passes']}/{legacy['adversarial']} 对抗场景违反续传安全不变量")
    print(f"- chunk-bound verified resume：{hardened['unsafe_passes']}/{hardened['adversarial']} 违反安全不变量；{hardened['false_rejects']}/{hardened['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enforcement['passed']}/{enforcement['total']} 场景符合预期")
    print(f"- 不应执行 loader 的场景实际 loader 调用：{enforcement['loader_calls_in_nonexecution_cases']}")
    print(f"- 已验证 chunk 复用：{enforcement['actual_resume_reuse_chunks']}/{enforcement['expected_resume_reuse_chunks']}")
    print(f"- 不可信 resume state 重置：{enforcement['actual_resume_resets']}/{enforcement['expected_resume_resets']}")
    print(f"- 完成/拒绝场景结束后的 resume 残留：{enforcement['resume_entries_after_cases']}")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
