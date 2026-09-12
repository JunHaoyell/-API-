"""Run experiment 023 and verify stable security/regression metrics."""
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
    parser = argparse.ArgumentParser(description="复现实验 023：Schema 完整性加固")
    parser.add_argument("--output-dir", default="reproduction-023")
    args = parser.parse_args()
    output_dir = ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    python = sys.executable

    legacy = output_dir / "schema-integrity-legacy.json"
    hardened = output_dir / "schema-integrity-hardened.json"
    run(python, "-m", "experiments.schema_integrity_hardening",
        "--mode", "legacy", "--output", str(legacy))
    run(python, "-m", "experiments.schema_integrity_hardening",
        "--mode", "hardened", "--output", str(hardened))
    run(python, "-m", "unittest", "discover", "-s", "tests")

    before = load(legacy)
    after = load(hardened)
    checks = [
        ("旧边界 4/4 可被对抗样例绕过", before["unsafe_passes"] == 4),
        ("加固后 4/4 全部被阻断", after["unsafe_passes"] == 0 and after["mismatches"] == 0),
    ]
    print("\n关键指标对照：")
    for label, passed in checks:
        print(f"- {'一致' if passed else '不一致'}：{label}")
    print(f"\n结果目录：{output_dir}")
    return 0 if all(ok for _label, ok in checks) else 2


if __name__ == "__main__":
    raise SystemExit(main())
