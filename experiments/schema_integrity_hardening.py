"""Experiment 023: adversarial checks for executable-schema integrity hardening."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vdnc_vm.schema_validation import (
    ExecutableSchemaRegistry,
    SchemaValidationError,
    build_default_schema_registry,
)


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/schema-integrity-hardening.json"


@dataclass
class LegacySchemaRegistry:
    """Minimal reproduction of the experiment-022 registry behavior."""

    schemas: dict[str, dict[str, Any]] = field(default_factory=dict)

    def register(self, schema_id: str, schema: dict[str, Any]) -> None:
        if schema_id in self.schemas:
            raise ValueError("duplicate schema")
        self._validate_document(schema)
        # Vulnerability: retain the caller-owned mutable object.
        self.schemas[schema_id] = schema

    def validate(self, schema_id: str, value: Any) -> None:
        schema = self.schemas[schema_id]
        expected = schema.get("type")
        if expected == "string" and not isinstance(value, str):
            raise ValueError("type mismatch")
        # Vulnerability: Python bool == 1.
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError("enum mismatch")
        # Vulnerability: object-only keywords are silently ignored for strings.
        if isinstance(value, dict):
            for name in schema.get("required", []):
                if name not in value:
                    raise ValueError("required property missing")

    @staticmethod
    def _validate_document(schema: dict[str, Any]) -> None:
        allowed = {
            "type", "required", "properties", "additionalProperties", "items",
            "minItems", "minLength", "enum", "pattern",
        }
        if set(schema) - allowed:
            raise ValueError("unsupported keyword")
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            re.compile(pattern)


def _legacy_default_pair() -> tuple[LegacySchemaRegistry, LegacySchemaRegistry]:
    # Reproduce the old shared-document construction with one shared builtin object.
    builtin = {"type": "string"}
    left, right = LegacySchemaRegistry(), LegacySchemaRegistry()
    left.register("vdnc.text-candidate/v1", builtin)
    right.register("vdnc.text-candidate/v1", builtin)
    return left, right


def _probe(mode: str, case_id: str) -> dict[str, Any]:
    hardened = mode == "hardened"

    if case_id == "post_registration_mutation":
        registry = ExecutableSchemaRegistry() if hardened else LegacySchemaRegistry()
        document = {"type": "string", "enum": ["ok"]}
        registry.register("probe/v1", document)
        document["enum"].append("evil")
        try:
            registry.validate("probe/v1", "evil")
        except (SchemaValidationError, ValueError):
            vulnerable = False
            observed = "rejected_after_external_mutation"
        else:
            vulnerable = True
            observed = "accepted_after_external_mutation"
        return {"vulnerable": vulnerable, "observed": observed}

    if case_id == "inapplicable_keyword":
        registry = ExecutableSchemaRegistry() if hardened else LegacySchemaRegistry()
        document = {"type": "string", "required": ["secret"]}
        try:
            registry.register("probe/v1", document)
        except ValueError:
            return {"vulnerable": False, "observed": "registration_rejected"}
        try:
            registry.validate("probe/v1", "hello")
        except (SchemaValidationError, ValueError):
            return {"vulnerable": False, "observed": "value_rejected"}
        return {"vulnerable": True, "observed": "constraint_silently_ignored"}

    if case_id == "shared_builtin_poisoning":
        if hardened:
            left = build_default_schema_registry()
            right = build_default_schema_registry()
            exposed = left.schemas
            exposed["vdnc.text-candidate/v1"].clear()
        else:
            left, right = _legacy_default_pair()
            left.schemas["vdnc.text-candidate/v1"].clear()
        try:
            right.validate("vdnc.text-candidate/v1", {"object": "should fail"})
        except (SchemaValidationError, ValueError):
            vulnerable = False
            observed = "peer_registry_remained_strict"
        else:
            vulnerable = True
            observed = "peer_registry_poisoned"
        return {"vulnerable": vulnerable, "observed": observed}

    if case_id == "enum_boolean_number_alias":
        registry = ExecutableSchemaRegistry() if hardened else LegacySchemaRegistry()
        registry.register("probe/v1", {"enum": [1]})
        try:
            registry.validate("probe/v1", True)
        except (SchemaValidationError, ValueError):
            vulnerable = False
            observed = "true_rejected"
        else:
            vulnerable = True
            observed = "true_accepted_as_1"
        return {"vulnerable": vulnerable, "observed": observed}

    raise ValueError(case_id)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        result = _probe(args.mode, case["id"])
        rows.append({**case, **result, "passed": not result["vulnerable"]})

    report = {
        "experiment": 23,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "unsafe_passes": sum(row["vulnerable"] for row in rows),
        "mismatches": sum(not row["passed"] for row in rows),
        "model_calls": 0,
        "results": rows,
    }
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
