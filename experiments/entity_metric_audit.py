"""Compare numeric-set verification with entity/metric binding on a frozen corpus."""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.schema import AcceptanceRule
from vdnc_vm.compiler import SemanticCompiler
from vdnc_vm.verification import verify


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["baseline", "binding"], required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--replay-reports", nargs="*", default=[])
    args = parser.parse_args()
    raw = Path("benchmarks/entity-metric-audit.json").read_bytes()
    rows = []
    for case in json.loads(raw):
        # Do not combine numbers_grounded with binding: a valid unit conversion
        # changes numeric surface values while preserving the typed quantity.
        rule = AcceptanceRule("numbers_grounded") if args.mode == "baseline" else AcceptanceRule(
            "entity_metrics_grounded", {"source": "source", "require_all": case["require_all"]}
        )
        result = verify(case["text"], (rule,), case["evidence"])
        rows.append({**case, "accepted": result.passed, "failures": list(result.failures)})
    report = {"mode": args.mode, "corpus_sha256": hashlib.sha256(raw).hexdigest(),
              "total": len(rows), "false_accepts": sum(r["accepted"] and not r["expected"] for r in rows),
              "false_rejects": sum(not r["accepted"] and r["expected"] for r in rows),
              "model_calls": 0, "results": rows}
    class NoModel:
        def generate_prompt(self, prompt):
            raise RuntimeError("Replay requires deterministic compilation")

    replays = []
    for filename in args.replay_reports:
        for old in json.loads(Path(filename).read_text())["results"]:
            if not old["passed"] or not old.get("compiled_program"):
                continue
            program = SemanticCompiler(NoModel()).compile(old["compiled_program"]["goal"])
            final = next(s for s in program.steps if s.id == program.final_step)
            if not any(r.type == "entity_metrics_grounded" for r in final.acceptance):
                continue
            context = {name: {"output": old["attempt_trace"][name][-1]["output"]} for name in final.depends_on}
            result = verify(old["output"], final.acceptance, context)
            replays.append({"report": filename, "case_id": old["case_id"], "seed": old["seed"],
                            "accepted": result.passed, "failures": list(result.failures)})
    if args.replay_reports:
        report["replay"] = {"recompiled_comparisons": len(replays),
                            "rejected": sum(not r["accepted"] for r in replays), "results": replays}
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in {"results", "replay"}}))
    if args.replay_reports:
        print(json.dumps({k: v for k, v in report["replay"].items() if k != "results"}))


if __name__ == "__main__":
    main()
