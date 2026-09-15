"""Run experiment 021 end to end and compare stable metrics with the reference run."""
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


def summary(path: Path) -> dict:
    return load(path)["summary"][0]


def main() -> int:
    parser = argparse.ArgumentParser(description="复现实验 021 并比较稳定指标")
    parser.add_argument("--model", default="gemma3:4b")
    parser.add_argument("--output-dir", default="reproduction-021")
    parser.add_argument("--skip-model", action="store_true")
    args = parser.parse_args()

    output_dir = ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    python = sys.executable

    output_only = output_dir / "capability-contract-output-only.json"
    fingerprint = output_dir / "capability-contract-fingerprint.json"
    enforcement = output_dir / "capability-contract-enforcement-results.json"
    run(python, "-m", "experiments.capability_contract_audit", "--mode", "output-only",
        "--output", str(output_only))
    run(python, "-m", "experiments.capability_contract_audit", "--mode", "fingerprint",
        "--output", str(fingerprint))
    run(python, "-m", "experiments.capability_contract_enforcement",
        "--output", str(enforcement))

    model_paths: dict[str, Path] = {}
    if not args.skip_model:
        neural = output_dir / "neural-capability-fallback-contract-results.json"
        mixed = output_dir / "implicit-contract-capability-contracts-seed11.json"
        model_paths = {"neural": neural, "mixed": mixed}
        run(
            python, "-m", "vdnc_vm", "benchmark",
            "benchmarks/neural-capability-fallback.json",
            "--models", args.model, "--modes", "vdnc", "--temperature", "0.2",
            "--seeds", "11", "23", "37", "--skip-warmup", "--output", str(neural),
        )
        run(
            python, "-m", "vdnc_vm", "benchmark",
            "benchmarks/grounded-writing-implicit.json",
            "--models", args.model, "--modes", "e2e", "--temperature", "0.2",
            "--seeds", "11", "--compiler-attempts", "1", "--timeout-seconds", "30",
            "--skip-warmup", "--output", str(mixed),
        )

    permutations = output_dir / "relation-permutations-capability-contracts.json"
    rejection = output_dir / "relation-safe-rejection-contracts.json"
    run(
        python, "-m", "vdnc_vm", "benchmark",
        "benchmarks/grounded-writing-relation-permutations.json",
        "--models", args.model, "--modes", "e2e", "--temperature", "0.2",
        "--seeds", "11", "23", "37", "--compiler-attempts", "1",
        "--timeout-seconds", "30", "--skip-warmup", "--output", str(permutations),
    )
    run(
        python, "-m", "vdnc_vm", "benchmark",
        "benchmarks/relation-safe-rejection.json",
        "--models", args.model, "--modes", "e2e", "--temperature", "0.2",
        "--seeds", "11", "--compiler-attempts", "1", "--timeout-seconds", "30",
        "--skip-warmup", "--output", str(rejection),
    )
    run(python, "-m", "unittest", "discover", "-s", "tests")

    checks = [
        ("输出类型基线错判 5/12", load(output_only)["mismatches"] == 5),
        ("完整指纹错判 0/12", load(fingerprint)["mismatches"] == 0),
        ("运行时强制执行 5/5", load(enforcement)["mismatches"] == 0),
        ("关系排列 18/18、零模型调用",
         summary(permutations)["passed"] == 18 and summary(permutations)["model_calls"] == 0),
        ("安全拒绝状态分别正确、零模型调用",
         [item["outcome"] for item in load(rejection)["results"]]
         == ["contract_conflict", "unsupported"]
         and summary(rejection)["model_calls"] == 0),
    ]
    if model_paths:
        neural_summary = summary(model_paths["neural"])
        mixed_summary = summary(model_paths["mixed"])
        checks.extend([
            ("本地模型回退 3/3、三次调用、零重试",
             neural_summary["passed"] == 3
             and neural_summary["model_calls"] == 3
             and neural_summary["retries"] == 0),
            ("六题混合回归 6/6、五次调用、零重试",
             mixed_summary["passed"] == 6
             and mixed_summary["model_calls"] == 5
             and mixed_summary["retries"] == 0),
        ])

    print("\n关键指标对照：")
    for label, passed in checks:
        print(f"- {'一致' if passed else '不一致'}：{label}")
    print(f"\n结果目录：{output_dir}")
    return 0 if all(passed for _label, passed in checks) else 2


if __name__ == "__main__":
    raise SystemExit(main())
