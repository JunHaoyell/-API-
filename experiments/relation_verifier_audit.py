"""Replay a frozen verifier corpus without starting a model.

Run from the project root: python3 -m experiments.relation_verifier_audit
"""
import argparse
import hashlib
import json
from pathlib import Path

from vdnc_vm.schema import AcceptanceRule, TaskProgram
from vdnc_vm.verification import verify


def audit(corpus):
    rows = []
    for case in corpus:
        result = verify(case["text"], tuple(AcceptanceRule(**r) for r in case["rules"]), case.get("evidence"))
        rows.append({**case, "accepted": result.passed, "failures": list(result.failures)})
    return {
        "total": len(rows),
        "false_accepts": sum(r["accepted"] and not r["expected"] for r in rows),
        "false_rejects": sum(not r["accepted"] and r["expected"] for r in rows),
        "model_calls": 0,
        "results": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default="benchmarks/relation-verifier-audit.json")
    parser.add_argument("--output", required=True)
    parser.add_argument("--replay-reports", nargs="*", default=[])
    args = parser.parse_args()
    raw = Path(args.corpus).read_bytes()
    report = audit(json.loads(raw))
    report["corpus_sha256"] = hashlib.sha256(raw).hexdigest()
    replays = []
    for filename in args.replay_reports:
        previous = json.loads(Path(filename).read_text())
        for row in previous["results"]:
            if not row["passed"] or not row.get("compiled_program"):
                continue
            program = TaskProgram.from_dict(row["compiled_program"])
            final = next(s for s in program.steps if s.id == program.final_step)
            trace = row["attempt_trace"]
            evidence = {name: {"output": trace[name][-1]["output"]} for name in final.depends_on}
            checked = verify(row["output"], final.acceptance, evidence)
            replays.append({"report": filename, "case_id": row["case_id"], "seed": row["seed"],
                            "accepted": checked.passed, "failures": list(checked.failures)})
    if args.replay_reports:
        report["replay"] = {"previously_passed": len(replays),
                            "now_rejected": sum(not r["accepted"] for r in replays), "results": replays}
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in {"results", "replay"}}, ensure_ascii=False))
    if args.replay_reports:
        print(json.dumps({k: v for k, v in report["replay"].items() if k != "results"}))


if __name__ == "__main__":
    main()
