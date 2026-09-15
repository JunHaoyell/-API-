"""Run experiment 022 end to end and compare its stable metrics."""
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


def route_schema_statuses(path: Path) -> tuple[set[str], set[str]]:
    inputs, outputs = set(), set()
    for result in load(path)["results"]:
        for routes in (result.get("route_trace") or {}).values():
            for route in routes:
                inputs.add(route["input_schema_status"])
                outputs.add(route["output_schema_status"])
    return inputs, outputs


def main() -> int:
    parser = argparse.ArgumentParser(description="复现实验 022 并比较稳定指标")
    parser.add_argument("--model", default="gemma3:4b")
    parser.add_argument("--output-dir", default="reproduction-022")
    parser.add_argument("--skip-model", action="store_true")
    args = parser.parse_args()
    output_dir = ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    python = sys.executable

    descriptor = output_dir / "executable-schema-descriptor-only.json"
    executable = output_dir / "executable-schema-results.json"
    run(python, "-m", "experiments.executable_schema_boundaries",
        "--mode", "descriptor-only", "--output", str(descriptor))
    run(python, "-m", "experiments.executable_schema_boundaries",
        "--mode", "executable", "--output", str(executable))

    permutations = output_dir / "relation-permutations-executable-schemas.json"
    rejection = output_dir / "relation-safe-rejection-executable-schemas.json"
    run(python, "-m", "vdnc_vm", "benchmark",
        "benchmarks/grounded-writing-relation-permutations.json",
        "--models", args.model, "--modes", "e2e", "--temperature", "0.2",
        "--seeds", "11", "23", "37", "--compiler-attempts", "1",
        "--timeout-seconds", "30", "--skip-warmup", "--output", str(permutations))
    run(python, "-m", "vdnc_vm", "benchmark",
        "benchmarks/relation-safe-rejection.json",
        "--models", args.model, "--modes", "e2e", "--temperature", "0.2",
        "--seeds", "11", "--compiler-attempts", "1", "--timeout-seconds", "30",
        "--skip-warmup", "--output", str(rejection))

    model_paths: dict[str, Path] = {}
    if not args.skip_model:
        neural = output_dir / "neural-capability-fallback-executable-schemas.json"
        mixed = output_dir / "implicit-contract-executable-schemas-seed11.json"
        model_paths = {"neural": neural, "mixed": mixed}
        run(python, "-m", "vdnc_vm", "benchmark",
            "benchmarks/neural-capability-fallback.json", "--models", args.model,
            "--modes", "vdnc", "--temperature", "0.2", "--seeds", "11", "23", "37",
            "--skip-warmup", "--output", str(neural))
        run(python, "-m", "vdnc_vm", "benchmark",
            "benchmarks/grounded-writing-implicit.json", "--models", args.model,
            "--modes", "e2e", "--temperature", "0.2", "--seeds", "11",
            "--compiler-attempts", "1", "--timeout-seconds", "30", "--skip-warmup",
            "--output", str(mixed))

    run(python, "-m", "unittest", "discover", "-s", "tests")
    baseline = load(descriptor)
    hardened = load(executable)
    perm_input, perm_output = route_schema_statuses(permutations)
    checks = [
        ("仅指纹基线：8 次错误接受、1 次错误选择",
         baseline["false_accepts"] == 8 and baseline["unsafe_selections"] == 1),
        ("可执行边界：12/12，零错判",
         hardened["mismatches"] == 0 and hardened["false_accepts"] == 0
         and hardened["unsafe_selections"] == 0),
        ("关系排列 18/18，54 个事件输入输出均有效",
         summary(permutations)["passed"] == 18
         and (perm_input, perm_output) == ({"valid"}, {"valid"})),
        ("安全拒绝状态不变且零模型调用",
         [item["outcome"] for item in load(rejection)["results"]]
         == ["contract_conflict", "unsupported"]
         and summary(rejection)["model_calls"] == 0),
    ]
    if model_paths:
        neural_summary = summary(model_paths["neural"])
        mixed_summary = summary(model_paths["mixed"])
        mixed_input, mixed_output = route_schema_statuses(model_paths["mixed"])
        checks.extend([
            ("本地模型回退 3/3、三次调用、零重试",
             neural_summary["passed"] == 3 and neural_summary["model_calls"] == 3
             and neural_summary["retries"] == 0),
            ("六题混合回归 6/6，13 个事件输入输出均有效",
             mixed_summary["passed"] == 6 and mixed_summary["model_calls"] == 5
             and mixed_summary["retries"] == 0
             and (mixed_input, mixed_output) == ({"valid"}, {"valid"})),
        ])

    print("\n关键指标对照：")
    for label, passed in checks:
        print(f"- {'一致' if passed else '不一致'}：{label}")
    print(f"\n结果目录：{output_dir}")
    return 0 if all(passed for _label, passed in checks) else 2


if __name__ == "__main__":
    raise SystemExit(main())
