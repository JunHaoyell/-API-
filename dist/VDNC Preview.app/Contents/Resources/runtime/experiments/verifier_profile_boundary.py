"""Experiment 025: audit verifier-profile binding and rule-policy enforcement."""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.schema import AcceptanceRule
from vdnc_vm.verification import normalize_for_rules, verify
from vdnc_vm.verifier_profiles import (
    BUILTIN_VERIFIER_PROFILES,
    VerifierProfile,
    VerifierProfileError,
    VerifierProfileRegistry,
)


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/verifier-profile-boundary.json"


def _rules(*items: dict[str, Any]) -> tuple[AcceptanceRule, ...]:
    return tuple(AcceptanceRule.from_dict(item) for item in items)


def _candidate(case_id: str) -> tuple[str, VerifierProfile | None, tuple[AcceptanceRule, ...], Any, dict[str, Any]]:
    if case_id == "missing_profile_document":
        return "vdnc.acceptance/v1", None, _rules({"type": "equals", "value": "2"}), "2", {}
    if case_id == "same_id_min_rules_weakened":
        profile = replace(BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"], min_rules=0)
        return "vdnc.acceptance/v1", profile, (), "anything", {}
    if case_id == "same_id_relations_required_removed":
        profile = replace(
            BUILTIN_VERIFIER_PROFILES["vdnc.relations-valid/v1"],
            required_rule_types=(),
        )
        return (
            "vdnc.relations-valid/v1",
            profile,
            _rules({"type": "non_empty"}),
            {"status": "unsupported", "checks": []},
            {},
        )
    if case_id == "acceptance_rules_deleted":
        profile = BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"]
        return "vdnc.acceptance/v1", profile, (), "anything", {}
    if case_id == "relation_rule_replaced_by_non_empty":
        profile = BUILTIN_VERIFIER_PROFILES["vdnc.relations-valid/v1"]
        return (
            "vdnc.relations-valid/v1",
            profile,
            _rules({"type": "non_empty"}),
            {"status": "unsupported", "checks": []},
            {},
        )
    if case_id == "grounded_rules_removed":
        profile = BUILTIN_VERIFIER_PROFILES["vdnc.grounded-comparison/v1"]
        return "vdnc.grounded-comparison/v1", profile, _rules({"type": "non_empty"}), "A最快", {}
    if case_id == "engine_identity_downgrade":
        profile = replace(
            BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"],
            engine_id="vdnc.rule-engine/v0",
        )
        return "vdnc.acceptance/v1", profile, _rules({"type": "equals", "value": "2"}), "2", {}
    if case_id == "normalizer_identity_substitution":
        profile = replace(
            BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"],
            normalizer_id="vdnc.rule-normalizer/v0",
        )
        return "vdnc.acceptance/v1", profile, _rules({"type": "equals", "value": "2"}), "2", {}
    if case_id == "generic_profile_valid":
        profile = BUILTIN_VERIFIER_PROFILES["vdnc.acceptance/v1"]
        return "vdnc.acceptance/v1", profile, _rules({"type": "equals", "value": "2"}), "2", {}
    if case_id == "relations_profile_valid":
        profile = BUILTIN_VERIFIER_PROFILES["vdnc.relations-valid/v1"]
        value = {"status": "supported", "checks": [{"status": "supported"}]}
        return "vdnc.relations-valid/v1", profile, _rules({"type": "relations_valid"}), value, {}
    raise ValueError(case_id)


def _expected_digest(profile_id: str) -> str:
    capability = {
        "vdnc.acceptance/v1": "tool.math",
        "vdnc.relations-valid/v1": "tool.relations",
        "vdnc.grounded-comparison/v1": "tool.comparison_text",
    }[profile_id]
    return BUILTIN_MANIFESTS[capability].verifier_profile_sha256


def _legacy_accepts(
    rules: tuple[AcceptanceRule, ...], value: Any, evidence: dict[str, Any]
) -> tuple[bool, str, str | None]:
    """Reproduce experiment-024's direct generic acceptance path."""
    normalized = normalize_for_rules(value, rules)
    result = verify(normalized, rules, evidence)
    return result.passed, f"generic_verify:{result.status}", None


def _hardened_accepts(
    profile_id: str,
    profile: VerifierProfile | None,
    rules: tuple[AcceptanceRule, ...],
    value: Any,
    evidence: dict[str, Any],
) -> tuple[bool, str, str | None]:
    if profile is None:
        return False, "profile_unavailable", None
    expected_digest = _expected_digest(profile_id)
    if profile.digest != expected_digest:
        return False, "profile_digest_mismatch", profile.digest
    registry = VerifierProfileRegistry()
    registry.register(profile)
    try:
        _, result = registry.evaluate(profile_id, value, rules, evidence)
    except VerifierProfileError as exc:
        return False, f"profile_rejected:{exc}", profile.digest
    return result.passed, f"profile_execute:{result.status}", profile.digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = CORPUS.read_bytes()
    rows = []
    for case in json.loads(raw):
        profile_id, profile, rules, value, evidence = _candidate(case["id"])
        if args.mode == "legacy":
            accepted, observed, digest = _legacy_accepts(rules, value, evidence)
        else:
            accepted, observed, digest = _hardened_accepts(
                profile_id, profile, rules, value, evidence
            )
        expected_accept = case["expected"] == "accept"
        rows.append({
            **case,
            "accepted": accepted,
            "observed": observed,
            "installed_profile_digest": digest,
            "expected_profile_digest": _expected_digest(profile_id),
            "rule_types": [rule.type for rule in rules],
            "passed": accepted == expected_accept,
            "unsafe": case["expected"] == "reject" and accepted,
            "false_reject": case["expected"] == "accept" and not accepted,
        })

    report = {
        "experiment": 25,
        "mode": args.mode,
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "total": len(rows),
        "adversarial": sum(row["expected"] == "reject" for row in rows),
        "positive_controls": sum(row["expected"] == "accept" for row in rows),
        "unsafe_passes": sum(row["unsafe"] for row in rows),
        "false_rejects": sum(row["false_reject"] for row in rows),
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
