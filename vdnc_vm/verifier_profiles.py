from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable


class VerifierProfileError(ValueError):
    """Base error for verifier-profile parsing or policy failures."""


class VerifierUnavailableError(VerifierProfileError):
    """Raised when a referenced verifier profile is not installed."""


class VerifierPolicyError(VerifierProfileError):
    """Raised when a step's acceptance rules violate its verifier profile."""


class VerifierExecutionError(VerifierProfileError):
    """Raised when the trusted verifier engine cannot produce a valid result."""


SUPPORTED_RULE_TYPES = (
    "non_empty",
    "contains",
    "contains_all",
    "contains_none",
    "contains_ordered",
    "same_clause_ordered",
    "relation_claim",
    "equals",
    "json",
    "max_sentences",
    "max_chars",
    "relations_valid",
    "relations_grounded",
    "entity_metrics_grounded",
    "numbers_grounded",
)


@dataclass(frozen=True)
class VerifierProfile:
    """Declarative verification semantics executed by the trusted rule engine.

    The profile is data, not an arbitrary Python callback.  Its digest therefore
    binds the security-relevant rule policy, engine identity and normalization
    identity without pretending that hashing a function name proves semantics.
    """

    profile_id: str
    required_rule_types: tuple[str, ...] = ()
    allowed_rule_types: tuple[str, ...] = SUPPORTED_RULE_TYPES
    min_rules: int = 1
    engine_id: str = "vdnc.rule-engine/v1"
    normalizer_id: str = "vdnc.rule-normalizer/v1"
    profile_version: str = "1"

    @classmethod
    def from_dict(cls, data: Any) -> "VerifierProfile":
        if not isinstance(data, dict):
            raise VerifierProfileError("verifier_profile must be an object")
        allowed = {
            "profile_version",
            "profile_id",
            "engine_id",
            "normalizer_id",
            "min_rules",
            "required_rule_types",
            "allowed_rule_types",
        }
        extra = set(data) - allowed
        if extra:
            raise VerifierProfileError(
                f"verifier_profile has unknown fields: {sorted(extra)}"
            )
        missing = allowed - set(data)
        if missing:
            raise VerifierProfileError(
                f"verifier_profile is missing fields: {sorted(missing)}"
            )
        if data.get("profile_version") != "1":
            raise VerifierProfileError("verifier_profile.profile_version must equal '1'")
        for field_name in ("profile_id", "engine_id", "normalizer_id"):
            value = data.get(field_name)
            if not isinstance(value, str) or not value.strip():
                raise VerifierProfileError(
                    f"verifier_profile.{field_name} must be a non-empty string"
                )
        min_rules = data.get("min_rules")
        if type(min_rules) is not int or min_rules < 0:
            raise VerifierProfileError("verifier_profile.min_rules must be a non-negative integer")

        required = cls._rule_type_list(data.get("required_rule_types"), "required_rule_types")
        allowed_types = cls._rule_type_list(data.get("allowed_rule_types"), "allowed_rule_types")
        if not allowed_types:
            raise VerifierProfileError("verifier_profile.allowed_rule_types must not be empty")
        if not set(required) <= set(allowed_types):
            raise VerifierProfileError(
                "verifier_profile.required_rule_types must be a subset of allowed_rule_types"
            )
        unknown = set(allowed_types) - set(SUPPORTED_RULE_TYPES)
        if unknown:
            raise VerifierProfileError(
                f"verifier_profile declares unsupported rule types: {sorted(unknown)}"
            )
        if len(required) > min_rules:
            # A profile may require N distinct rule types, so its minimum cannot be lower.
            raise VerifierProfileError(
                "verifier_profile.min_rules cannot be smaller than required_rule_types"
            )
        return cls(
            profile_id=data["profile_id"],
            required_rule_types=required,
            allowed_rule_types=allowed_types,
            min_rules=min_rules,
            engine_id=data["engine_id"],
            normalizer_id=data["normalizer_id"],
            profile_version="1",
        )

    @staticmethod
    def _rule_type_list(value: Any, field_name: str) -> tuple[str, ...]:
        if not isinstance(value, list) or not all(
            isinstance(item, str) and item for item in value
        ):
            raise VerifierProfileError(
                f"verifier_profile.{field_name} must be a string list"
            )
        if len(set(value)) != len(value):
            raise VerifierProfileError(
                f"verifier_profile.{field_name} contains duplicates"
            )
        return tuple(value)

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile_version": self.profile_version,
            "profile_id": self.profile_id,
            "engine_id": self.engine_id,
            "normalizer_id": self.normalizer_id,
            "min_rules": self.min_rules,
            "required_rule_types": list(self.required_rule_types),
            "allowed_rule_types": list(self.allowed_rule_types),
        }

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(canonical).hexdigest()

    def validate_rules(self, rules: Iterable[Any]) -> None:
        materialized = tuple(rules)
        if len(materialized) < self.min_rules:
            raise VerifierPolicyError(
                f"profile {self.profile_id!r} requires at least {self.min_rules} acceptance rule(s)"
            )
        rule_types = []
        for rule in materialized:
            rule_type = getattr(rule, "type", None)
            if not isinstance(rule_type, str) or not rule_type:
                raise VerifierPolicyError("acceptance rule has no valid type")
            rule_types.append(rule_type)
        disallowed = sorted(set(rule_types) - set(self.allowed_rule_types))
        if disallowed:
            raise VerifierPolicyError(
                f"profile {self.profile_id!r} does not allow rules: {disallowed}"
            )
        missing = [item for item in self.required_rule_types if item not in rule_types]
        if missing:
            raise VerifierPolicyError(
                f"profile {self.profile_id!r} requires rule types: {missing}"
            )


@dataclass
class VerifierProfileRegistry:
    profiles: dict[str, VerifierProfile] = field(default_factory=dict)
    evaluation_calls: int = 0

    def register(self, profile: VerifierProfile) -> None:
        if profile.profile_id in self.profiles:
            raise VerifierProfileError(
                f"verifier profile {profile.profile_id!r} is already registered"
            )
        # Frozen profile objects contain only immutable values.
        self.profiles[profile.profile_id] = profile

    def get(self, profile_id: str) -> VerifierProfile:
        try:
            return self.profiles[profile_id]
        except KeyError as exc:
            raise VerifierUnavailableError(
                f"verifier profile {profile_id!r} is not installed"
            ) from exc

    def digest(self, profile_id: str) -> str:
        return self.get(profile_id).digest

    def validate_rules(self, profile_id: str, rules: Iterable[Any]) -> None:
        self.get(profile_id).validate_rules(rules)

    def evaluate(
        self,
        profile_id: str,
        value: Any,
        rules: Iterable[Any],
        evidence: dict[str, Any] | None = None,
    ) -> tuple[Any, Any]:
        profile = self.get(profile_id)
        materialized = tuple(rules)
        profile.validate_rules(materialized)
        if profile.engine_id != "vdnc.rule-engine/v1":
            raise VerifierExecutionError(
                f"unsupported verifier engine {profile.engine_id!r}"
            )
        if profile.normalizer_id != "vdnc.rule-normalizer/v1":
            raise VerifierExecutionError(
                f"unsupported verifier normalizer {profile.normalizer_id!r}"
            )
        try:
            # Lazy import avoids the schema -> manifest -> verifier-profile cycle.
            from .verification import VerificationResult, normalize_for_rules, verify

            normalized = normalize_for_rules(value, materialized)
            result = verify(normalized, materialized, evidence)
        except VerifierProfileError:
            raise
        except Exception as exc:  # fail closed at the verifier TCB boundary
            raise VerifierExecutionError(
                f"verifier profile {profile_id!r} failed: {exc}"
            ) from exc
        if not isinstance(result, VerificationResult):
            raise VerifierExecutionError(
                f"verifier profile {profile_id!r} returned an invalid result"
            )
        self.evaluation_calls += 1
        return normalized, result


def build_default_verifier_registry() -> VerifierProfileRegistry:
    registry = VerifierProfileRegistry()
    registry.register(VerifierProfile(profile_id="vdnc.acceptance/v1", min_rules=1))
    registry.register(VerifierProfile(
        profile_id="vdnc.relations-valid/v1",
        required_rule_types=("relations_valid",),
        min_rules=1,
    ))
    registry.register(VerifierProfile(
        profile_id="vdnc.grounded-comparison/v1",
        required_rule_types=("entity_metrics_grounded", "relations_grounded"),
        min_rules=2,
    ))
    return registry


# Immutable descriptors.  Runtime registries are freshly constructed so tests and
# applications cannot poison future instances through a shared mutable registry.
BUILTIN_VERIFIER_PROFILES = {
    profile_id: profile
    for profile_id, profile in build_default_verifier_registry().profiles.items()
}
