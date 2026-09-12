from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .backends import DemoBackend, OllamaBackend
from .benchmark import BenchmarkRunner, load_cases, summarize
from .capabilities import build_default_registry
from .compiler import SemanticCompiler
from .runtime import ExecutionFailed, NeuralCapabilityVM
from .schema import TaskProgram


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Verification-Driven Neural Capability VM")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run JSON task bytecode")
    run.add_argument("program", type=Path)
    run.add_argument("--backend", choices=("demo", "ollama"), default="demo")
    run.add_argument("--model", default="qwen3:4b")
    run.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    run.add_argument("--think", action="store_true")

    ask = subparsers.add_parser("ask", help="compile and run a natural-language task")
    ask.add_argument("task")
    ask.add_argument("--model", default="gemma3:4b")
    ask.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ask.add_argument("--show-program", action="store_true")
    ask.add_argument("--think", action="store_true")

    benchmark = subparsers.add_parser("benchmark", help="compare direct and VDNC execution")
    benchmark.add_argument("suite", type=Path)
    benchmark.add_argument("--models", nargs="+", default=["gemma3:4b"])
    benchmark.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    benchmark.add_argument("--output", type=Path)
    benchmark.add_argument("--think", action="store_true")
    benchmark.add_argument(
        "--temperature",
        type=float,
        default=0.0,
        help="模型采样温度；多 seed 稳定性实验建议使用 0.2",
    )
    benchmark.add_argument("--repetitions", type=int, default=1)
    benchmark.add_argument(
        "--seeds",
        nargs="+",
        type=int,
        help="使用指定随机种子分别运行一轮；设置后取代 --repetitions",
    )
    benchmark.add_argument(
        "--modes",
        nargs="+",
        choices=("direct", "vdnc", "adaptive", "cascade", "selective", "routing", "e2e"),
        default=("direct", "vdnc", "adaptive", "cascade", "selective", "e2e"),
        help="只运行指定模式；例如 --modes cascade selective",
    )
    benchmark.add_argument(
        "--timeout-seconds",
        type=int,
        default=120,
        help="每次本地模型调用的最长等待时间",
    )
    benchmark.add_argument(
        "--compiler-attempts",
        type=int,
        default=3,
        help="语义编译失败后的最大尝试次数",
    )
    benchmark.add_argument(
        "--skip-warmup",
        action="store_true",
        help="跳过模型预热；首次实际调用的冷启动将计入任务耗时",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "benchmark":
        return _run_benchmark(args)

    if args.command == "ask":
        backend = OllamaBackend(
            model=args.model, base_url=args.ollama_url, think=args.think
        )
        try:
            program = SemanticCompiler(backend).compile(args.task)
        except RuntimeError as exc:
            print(f"编译失败：{exc}", file=sys.stderr)
            return 1
        if args.show_program:
            print("编译后的任务：")
            print(json.dumps(_program_as_dict(program), ensure_ascii=False, indent=2))
    else:
        raw_program = json.loads(args.program.read_text(encoding="utf-8"))
        program = TaskProgram.from_dict(raw_program)
        if args.backend == "ollama":
            backend = OllamaBackend(
                model=args.model, base_url=args.ollama_url, think=args.think
            )
        else:
            backend = DemoBackend()

    vm = NeuralCapabilityVM(build_default_registry(backend))
    try:
        report = vm.run(program)
    except RuntimeError as exc:
        status = exc.status if isinstance(exc, ExecutionFailed) else "execution_error"
        print(f"运行失败 [{status}]：{exc}", file=sys.stderr)
        return 1

    print(f"目标：{report.goal}")
    for step_id, step_report in report.steps.items():
        switches = sum(route.action == "fallback" for route in step_report.routes)
        print(
            f"步骤 {step_id}：能力 {step_report.selected_capability}，"
            f"{len(step_report.attempts)} 次候选，{switches} 次能力切换，通过"
        )
    print(f"结果：{report.final_output}")
    return 0


def _run_benchmark(args: argparse.Namespace) -> int:
    try:
        cases = load_cases(args.suite)
        runner = BenchmarkRunner(
            lambda model: OllamaBackend(
                model=model,
                base_url=args.ollama_url,
                think=args.think,
                timeout_seconds=args.timeout_seconds,
                temperature=args.temperature,
            ),
            compiler_attempts=args.compiler_attempts,
        )
        results = runner.run(
            cases,
            args.models,
            repetitions=args.repetitions,
            modes=args.modes,
            on_progress=lambda message: print(message, file=sys.stderr, flush=True),
            warmup=not args.skip_warmup,
            seeds=args.seeds,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"基准测试失败：{exc}", file=sys.stderr)
        return 1

    rows = summarize(results)
    print("模型\t模式\t通过率\t平均秒/题\t调用\t输入Token\t输出Token\t重试\t进入VDNC\t能力切换\t确定性修复\t零模型任务")
    for row in rows:
        print(
            f"{row['model']}\t{row['mode']}\t{row['passed']}/{row['total']}\t"
            f"{row['average_seconds']:.2f}\t{row['model_calls']}\t"
            f"{row['prompt_tokens']}\t{row['output_tokens']}\t{row['retries']}\t"
            f"{row['fallbacks']}\t{row['capability_switches']}\t"
            f"{row['normalizations']}\t"
            f"{row['zero_model_tasks']}/{row['total']}"
        )

    print("\n模型启动：")
    for startup in runner.startup_metrics:
        if startup.get("skipped"):
            print(f"- {startup['model']}：已跳过预热")
            continue
        print(
            f"- {startup['model']}：{startup['elapsed_seconds']:.2f}秒，"
            f"{startup['model_calls']}次调用，"
            f"输入Token {startup['prompt_tokens']}，"
            f"输出Token {startup['output_tokens']}"
        )

    failures = [result for result in results if not result.passed]
    if failures:
        print("\n未通过项目：")
        for result in failures:
            reason = result.error or result.output
            print(
                f"- {result.model}/{result.mode}/{result.case_id} "
                f"[{result.outcome}]: {reason}"
            )

    if args.output:
        payload = {
            "summary": rows,
            "startup": runner.startup_metrics,
            "results": [result.as_dict() for result in results],
        }
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n详细报告：{args.output}")
    return 0


def _program_as_dict(program: TaskProgram) -> dict:
    return {
        "version": program.version,
        "goal": program.goal,
        "final_step": program.final_step,
        "steps": [
            {
                "id": step.id,
                "capability": step.capability,
                "fallback_capabilities": list(step.fallback_capabilities),
                "capability_contract": (
                    step.capability_contract.as_dict()
                    if step.capability_contract is not None
                    else None
                ),
                "instruction": step.instruction,
                "input": step.input,
                "depends_on": list(step.depends_on),
                "control_dependencies": list(step.control_dependencies),
                "max_attempts": step.max_attempts,
                "acceptance": [
                    {"type": rule.type, "value": rule.value}
                    for rule in step.acceptance
                ],
            }
            for step in program.steps
        ],
    }


if __name__ == "__main__":
    raise SystemExit(main())
