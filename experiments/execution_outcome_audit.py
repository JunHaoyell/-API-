"""Audit generic failure reporting against typed VM execution outcomes."""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.capabilities import CapabilityError, CapabilityRegistry
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram


CORPUS = Path("benchmarks/execution-outcome-audit.json")


def _program(capability, acceptance=None, max_attempts=1):
    return TaskProgram.from_dict({
        "goal": "execution outcome audit",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": capability,
            "max_attempts": max_attempts,
            "acceptance": acceptance or [],
        }],
    })


def _execute(scenario):
    registry = CapabilityRegistry()
    if scenario == "verified":
        registry.register("probe", lambda step, context, feedback: "ok")
        program = _program("probe", [{"type": "contains", "value": "ok"}])
    elif scenario == "repaired":
        outputs = iter(("bad", "ok"))
        registry.register("probe", lambda step, context, feedback: next(outputs))
        program = _program("probe", [{"type": "contains", "value": "ok"}], 2)
    elif scenario == "exhausted":
        registry.register("probe", lambda step, context, feedback: "bad")
        program = _program("probe", [{"type": "contains", "value": "ok"}], 3)
    elif scenario in {"contract_conflict", "unsupported"}:
        source_status = "contradicted" if scenario == "contract_conflict" else "unsupported"
        registry.register("probe", lambda step, context, feedback: {
            "status": source_status, "checks": [], "reason": "frozen audit",
        })
        program = _program("probe", [{"type": "relations_valid"}], 5)
    elif scenario == "missing_capability":
        program = _program("not.installed", max_attempts=5)
    elif scenario == "capability_error":
        def reject(step, context, feedback):
            raise CapabilityError("frozen capability rejection")
        registry.register("probe", reject)
        program = _program("probe", max_attempts=5)
    elif scenario == "malformed_guard":
        registry.register("probe", lambda step, context, feedback: {
            "status": "supported", "checks": [],
        })
        program = _program("probe", [{"type": "relations_valid"}], 2)
    elif scenario == "unknown_rule":
        registry.register("probe", lambda step, context, feedback: "ok")
        program = _program("probe", [{"type": "future_rule"}], 2)
    elif scenario == "runtime_error":
        def crash(step, context, feedback):
            raise RuntimeError("unexpected runtime failure")
        registry.register("probe", crash)
        program = _program("probe", max_attempts=5)
    else:
        raise ValueError(f"unknown scenario: {scenario}")

    try:
        report = NeuralCapabilityVM(registry).run(program)
        return "completed", len(report.steps["probe"].attempts)
    except ExecutionFailed as exc:
        attempts = len(exc.step_report.attempts) if exc.step_report is not None else 0
        return exc.status, attempts
    except RuntimeError:
        return "execution_error", 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["generic", "typed"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        typed_outcome, attempts = _execute(case["scenario"])
        actual_outcome = (
            typed_outcome
            if args.mode == "typed" or typed_outcome == "completed"
            else "execution_failed"
        )
        row = {
            **case,
            "actual_outcome": actual_outcome,
            "actual_attempts": attempts,
        }
        row["passed"] = (
            actual_outcome == case["expected_outcome"]
            and attempts == case["expected_attempts"]
        )
        rows.append(row)

    report = {
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "outcomes": {
            outcome: sum(row["actual_outcome"] == outcome for row in rows)
            for outcome in sorted({row["actual_outcome"] for row in rows})
        },
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in report.items() if key != "results"}))


if __name__ == "__main__":
    main()
