"""Run experiment 024 and verify stable manifest-binding security metrics."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(*args: str) -> None:
    print("\n运行：" + " ".join(args), flush=True)
    subprocess.run(args, cwd=ROOT, check=True)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="复现实验 024：Capability Manifest 内容绑定")
    parser.add_argument("--output-dir", default="reproduction-024")
    args = parser.parse_args()
    output_dir = ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    python = sys.executable

    legacy = output_dir / "capability-manifest-binding-legacy.json"
    hardened = output_dir / "capability-manifest-binding-hardened.json"
    enforcement = output_dir / "capability-manifest-enforcement.json"

    run(python, "-m", "experiments.capability_manifest_binding",
        "--mode", "legacy", "--output", str(legacy))
    run(python, "-m", "experiments.capability_manifest_binding",
        "--mode", "hardened", "--output", str(hardened))
    run(python, "-m", "experiments.capability_manifest_enforcement",
        "--output", str(enforcement))
    run(python, "-m", "unittest", "discover", "-s", "tests")

    before = load(legacy)
    after = load(hardened)
    runtime = load(enforcement)
    checks = [
        ("旧契约边界对 8/8 manifest 对抗样例均错误放行",
         before["unsafe_passes"] == 8 and before["false_rejects"] == 0),
        ("内容绑定后 8/8 对抗样例全部阻断，2/2 正向控制保持可用",
         after["unsafe_passes"] == 0 and after["false_rejects"] == 0
         and after["mismatches"] == 0),
        ("运行时 6/6 场景符合预期",
         runtime["passed"] == 6 and runtime["total"] == 6),
        ("所有应拒绝场景都在 handler 执行前停止",
         runtime["handler_calls_in_rejected_cases"] == 0),
    ]
    print("\n关键指标对照：")
    for label, passed in checks:
        print(f"- {'一致' if passed else '不一致'}：{label}")
    print(f"\n结果目录：{output_dir}")
    return 0 if all(ok for _label, ok in checks) else 2


if __name__ == "__main__":
    raise SystemExit(main())
