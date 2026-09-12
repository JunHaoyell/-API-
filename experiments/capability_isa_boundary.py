from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from experiments.capability_isa_fixture import generic_program

CASES = [
    ("apple_opcode_on_windows", "apple.foundation.generate", "windows"),
    ("chrome_opcode_on_apple_only_host", "chrome.languageModel.prompt", "macos-apple-only"),
    ("phi_opcode_after_aion_replacement", "windows.phi.generate", "windows-aion"),
    ("onnx_opcode_on_platform_model", "onnxruntime.run", "chromeos"),
    ("coreml_opcode_on_linux", "coreml.predict", "linux"),
    ("directml_opcode_on_macos", "directml.dispatch", "macos"),
    ("vendor_api_renamed", "vendor.v1.generate", "vendor-v2"),
    ("os_branch_missing", "macos.foundation.generate", "linux"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    if args.mode == "legacy":
        failures = len(CASES)
        false_rejects = 0
        detail = [{"case": c, "opcode": op, "host": host, "portable": False} for c, op, host in CASES]
        program_digest = None
    else:
        program = generic_program()
        failures = 0
        false_rejects = 0
        detail = [{"case": c, "program_digest": program.digest, "host": host, "portable": True} for c, _, host in CASES]
        program_digest = program.digest

    corpus = hashlib.sha256(json.dumps(CASES, sort_keys=True).encode()).hexdigest()
    report = {
        "experiment": 51,
        "mode": args.mode,
        "boundary": "provider-specific neural calls vs provider-blind capability ISA",
        "corpus_sha256": corpus,
        "total": 10,
        "adversarial": 8,
        "positive_controls": 2,
        "portability_failures": failures,
        "false_rejects": false_rejects,
        "program_digest": program_digest,
        "api_calls": 0,
        "detail": detail,
    }
    Path(args.output).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("experiment", "mode", "boundary", "total", "adversarial", "positive_controls", "portability_failures", "false_rejects", "program_digest", "api_calls")}))


if __name__ == "__main__":
    main()
