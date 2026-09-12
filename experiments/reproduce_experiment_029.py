"""One-command reproduction for Experiment 029."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-029"


def run(*args: str) -> None:
    cmd = [sys.executable, *args]
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def load(name: str) -> dict:
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    run("-m", "experiments.persistent_cache_boundary", "--mode", "legacy", "--output", str(OUT / "persistent-cache-legacy.json"))
    run("-m", "experiments.persistent_cache_boundary", "--mode", "hardened", "--output", str(OUT / "persistent-cache-hardened.json"))
    run("-m", "experiments.persistent_cache_enforcement", "--output", str(OUT / "persistent-cache-enforcement.json"))
    run("-m", "unittest", "discover", "-s", "tests")

    legacy = load("persistent-cache-legacy.json")
    hardened = load("persistent-cache-hardened.json")
    enforcement = load("persistent-cache-enforcement.json")
    print("\n关键指标对照：")
    print(f"- direct-file/offset 持久化基线：{legacy['unsafe_passes']}/{legacy['adversarial']} 对抗场景违反崩溃一致性不变量")
    print(f"- crash-safe persistent cache：{hardened['unsafe_passes']}/{hardened['adversarial']} 违反安全不变量；{hardened['false_rejects']}/{hardened['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enforcement['passed']}/{enforcement['total']} 场景符合预期")
    print(f"- 实际硬退出 crash point：{enforcement['actual_crash_exits']}/{enforcement['expected_crash_exits']}")
    print(f"- 不应执行 loader 的场景实际 loader 调用：{enforcement['loader_calls_in_nonexecution_cases']}")
    print(f"- 崩溃后 verified chunk 复用：{enforcement['actual_resume_reuse_chunks']}/{enforcement['expected_resume_reuse_chunks']}")
    print(f"- 所有场景结束后的 staging 残留：{enforcement['staging_entries_after_cases']}")
    print(f"- 所有场景结束后的 resume 残留：{enforcement['resume_entries_after_cases']}")
    print(f"\n结果目录：{OUT}")


if __name__ == "__main__":
    main()
