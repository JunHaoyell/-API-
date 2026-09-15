from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-regression", action="store_true")
    args = parser.parse_args()
    python = sys.executable
    output = ROOT / "reproduction-065"
    output.mkdir(exist_ok=True)
    run([str(ROOT / "macos/VDNCPreview/build.sh")])
    run([str(ROOT / "macos/VDNCPreview/package_dmg.sh")])
    run([python, "-m", "experiments.relocated_distribution_probe", "--output", str(output / "relocated-distribution.json")])
    run([python, "-m", "unittest", "tests.test_relocated_distribution", "tests.test_bundled_runtime", "tests.test_preview_runtime"])
    if args.full_regression:
        run([python, "-m", "unittest", "discover", "-s", "tests", "-q"])


if __name__ == "__main__":
    main()
