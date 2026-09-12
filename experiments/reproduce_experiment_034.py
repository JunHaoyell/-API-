from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-034"
OUT.mkdir(exist_ok=True)


def run(module: str, *args: str) -> None:
    cmd = [sys.executable, "-m", module, *args]
    print("运行：" + " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def main() -> None:
    try:
        import cryptography  # noqa: F401
    except ImportError:
        raise SystemExit(
            "Experiment 034 requires cryptography>=42. Install with: "
            "python3 -m pip install 'cryptography>=42'"
        )
    run(
        "experiments.release_freshness_boundary", "--mode", "legacy", "--output",
        str(OUT / "release-freshness-legacy.json"),
    )
    run(
        "experiments.release_freshness_boundary", "--mode", "hardened", "--output",
        str(OUT / "release-freshness-hardened.json"),
    )
    run(
        "experiments.release_freshness_enforcement", "--output",
        str(OUT / "release-freshness-enforcement.json"),
    )
    run("unittest", "discover", "-s", "tests")

    legacy = json.loads((OUT / "release-freshness-legacy.json").read_text())
    hard = json.loads((OUT / "release-freshness-hardened.json").read_text())
    enf = json.loads((OUT / "release-freshness-enforcement.json").read_text())
    print("\n关键指标对照：")
    print(f"- 仅验证签名、不验证 freshness：{legacy['unsafe_passes']}/8 rollback/freshness 对抗样例错误放行")
    print(f"- signed release epoch + monotonic floor：{hard['unsafe_passes']}/8 错误放行；{hard['false_rejects']}/2 正向控制误拒绝")
    print(f"- 运行时：{enf['passed']}/{enf['total']} 场景符合预期")
    print(f"- 不应执行 loader 的目标场景实际 loader 调用：{enf['loader_calls_in_nonexecution_cases']}")
    print(f"- bundle pointer 切换后硬崩溃：{enf['actual_crash_exit']}/{enf['expected_crash_exit']}；重启 recovery 已推进 rollback floor")
    print(f"- higher signed release 下载失败时保持当前 floor：{enf['failed_future_floor_preserved']}/1")
    print(f"结果目录：{OUT}")


if __name__ == "__main__":
    main()
