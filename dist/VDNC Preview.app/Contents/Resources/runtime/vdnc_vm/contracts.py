from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any


class ContractError(ValueError):
    """Raised when a capability contract descriptor is malformed."""


@dataclass(frozen=True)
class CapabilityContract:
    input_schema: str
    output_schema: str
    verifier_profile: str
    version: str = "1"

    @classmethod
    def from_dict(cls, data: Any) -> "CapabilityContract":
        if not isinstance(data, dict):
            raise ContractError("capability_contract must be an object")
        allowed = {"input_schema", "output_schema", "verifier_profile", "version"}
        extra = set(data) - allowed
        if extra:
            raise ContractError(f"capability_contract has unknown fields: {sorted(extra)}")
        values = {
            field: data.get(field, "1" if field == "version" else None)
            for field in allowed
        }
        for field, value in values.items():
            if not isinstance(value, str) or not value.strip():
                raise ContractError(f"capability_contract.{field} must be a non-empty string")
        return cls(
            input_schema=values["input_schema"],
            output_schema=values["output_schema"],
            verifier_profile=values["verifier_profile"],
            version=values["version"],
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "verifier_profile": self.verifier_profile,
            "version": self.version,
        }

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(canonical).hexdigest()


TEXT_MODEL_CONTRACT = CapabilityContract(
    input_schema="vdnc.text-step/v1",
    output_schema="vdnc.text-candidate/v1",
    verifier_profile="vdnc.acceptance/v1",
)
MATH_CONTRACT = CapabilityContract(
    input_schema="vdnc.math-expression/v1",
    output_schema="vdnc.decimal-text/v1",
    verifier_profile="vdnc.acceptance/v1",
)
TEMPLATE_CONTRACT = CapabilityContract(
    input_schema="vdnc.template-context/v1",
    output_schema="vdnc.text-candidate/v1",
    verifier_profile="vdnc.acceptance/v1",
)
RECORDS_CONTRACT = CapabilityContract(
    input_schema="vdnc.records-query/v1",
    output_schema="vdnc.scalar-text/v1",
    verifier_profile="vdnc.acceptance/v1",
)
LITERAL_CONTRACT = CapabilityContract(
    input_schema="vdnc.literal-value/v1",
    output_schema="vdnc.text-candidate/v1",
    verifier_profile="vdnc.acceptance/v1",
)
RELATIONS_CONTRACT = CapabilityContract(
    input_schema="vdnc.relation-claims/v1",
    output_schema="vdnc.relation-assessment/v1",
    verifier_profile="vdnc.relations-valid/v1",
)
COMPARISON_TEXT_CONTRACT = CapabilityContract(
    input_schema="vdnc.comparison-evidence/v1",
    output_schema="vdnc.text-candidate/v1",
    verifier_profile="vdnc.grounded-comparison/v1",
)
SENTIMENT_CONTRACT = CapabilityContract(
    input_schema="vdnc.sentiment-text/v1",
    output_schema="vdnc.sentiment-label/v1",
    verifier_profile="vdnc.acceptance/v1",
)
TRANSFORMER_PROBE_CONTRACT = CapabilityContract(
    input_schema="vdnc.token-id-sequence/v1",
    output_schema="vdnc.sha256-text/v1",
    verifier_profile="vdnc.acceptance/v1",
)
TRANSFORMER_TEXT_PROBE_CONTRACT = CapabilityContract(
    input_schema="vdnc.sentiment-text/v1",
    output_schema="vdnc.sha256-text/v1",
    verifier_profile="vdnc.acceptance/v1",
)

BUILTIN_CONTRACTS = {
    "model.text": TEXT_MODEL_CONTRACT,
    "tool.math": MATH_CONTRACT,
    "tool.template": TEMPLATE_CONTRACT,
    "tool.records": RECORDS_CONTRACT,
    "tool.literal": LITERAL_CONTRACT,
    "tool.relations": RELATIONS_CONTRACT,
    "tool.comparison_text": COMPARISON_TEXT_CONTRACT,
    "neural.sentiment.classify": SENTIMENT_CONTRACT,
    "neural.transformer.probe": TRANSFORMER_PROBE_CONTRACT,
    "neural.transformer.text-probe": TRANSFORMER_TEXT_PROBE_CONTRACT,
}
