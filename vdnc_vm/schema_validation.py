from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SchemaIssue:
    path: str
    message: str

    def render(self) -> str:
        return f"{self.path}: {self.message}"


class SchemaValidationError(ValueError):
    def __init__(self, schema_id: str, issues: list[SchemaIssue]) -> None:
        self.schema_id = schema_id
        self.issues = tuple(issues)
        super().__init__("; ".join(issue.render() for issue in issues))


class SchemaUnavailableError(LookupError):
    def __init__(self, schema_id: str) -> None:
        self.schema_id = schema_id
        super().__init__(f"schema {schema_id!r} is not installed")


@dataclass
class ExecutableSchemaRegistry:
    # Keep schema documents private. Registration takes a defensive copy and
    # public inspection returns a copy, so validation semantics cannot be
    # changed by mutating an object after registration or by mutating a value
    # obtained from the registry.
    _schemas: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)

    @property
    def schemas(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._schemas)

    def register(self, schema_id: str, schema: dict[str, Any]) -> None:
        if not isinstance(schema_id, str) or not schema_id:
            raise ValueError("schema id must be a non-empty string")
        if schema_id in self._schemas:
            raise ValueError(f"schema {schema_id!r} is already registered")
        if not isinstance(schema, dict):
            raise ValueError("schema document must be an object")
        document = copy.deepcopy(schema)
        _validate_schema_document(document, "$schema")
        self._schemas[schema_id] = document

    def validate(self, schema_id: str, value: Any) -> None:
        try:
            schema = self._schemas[schema_id]
        except KeyError as exc:
            raise SchemaUnavailableError(schema_id) from exc
        issues: list[SchemaIssue] = []
        _validate(value, schema, "$", issues)
        if issues:
            raise SchemaValidationError(schema_id, issues)

    def digest(self, schema_id: str) -> str:
        try:
            schema = self._schemas[schema_id]
        except KeyError as exc:
            raise SchemaUnavailableError(schema_id) from exc
        canonical = json.dumps(
            schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _validate(value: Any, schema: dict[str, Any], path: str, issues: list[SchemaIssue]) -> None:
    expected_type = schema.get("type")
    if expected_type is not None and not _matches_type(value, expected_type):
        names = ", ".join(expected_type) if isinstance(expected_type, list) else expected_type
        issues.append(SchemaIssue(path, f"expected {names}, got {_type_name(value)}"))
        return

    if "enum" in schema and not any(_json_equal(value, item) for item in schema["enum"]):
        issues.append(SchemaIssue(path, f"must be one of {schema['enum']!r}"))

    if isinstance(value, str):
        minimum = schema.get("minLength")
        if isinstance(minimum, int) and len(value) < minimum:
            issues.append(SchemaIssue(path, f"length must be at least {minimum}"))
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.fullmatch(pattern, value) is None:
            issues.append(SchemaIssue(path, f"does not match {pattern!r}"))

    if isinstance(value, list):
        minimum = schema.get("minItems")
        if isinstance(minimum, int) and len(value) < minimum:
            issues.append(SchemaIssue(path, f"must contain at least {minimum} items"))
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate(item, item_schema, f"{path}[{index}]", issues)

    if isinstance(value, dict):
        required = schema.get("required", [])
        for name in required:
            if name not in value:
                issues.append(SchemaIssue(f"{path}.{name}", "is required"))
        properties = schema.get("properties", {})
        for name, property_schema in properties.items():
            if name in value:
                _validate(value[name], property_schema, f"{path}.{name}", issues)
        additional = schema.get("additionalProperties", True)
        if additional is False:
            for name in value.keys() - properties.keys():
                issues.append(SchemaIssue(f"{path}.{name}", "is not allowed"))
        elif isinstance(additional, dict):
            for name in value.keys() - properties.keys():
                _validate(value[name], additional, f"{path}.{name}", issues)


_SCHEMA_KEYWORDS = {
    "type", "required", "properties", "additionalProperties", "items",
    "minItems", "minLength", "enum", "pattern",
}
_SCHEMA_TYPES = {"object", "array", "string", "boolean", "integer", "number", "null"}


def _validate_schema_document(schema: dict[str, Any], path: str) -> None:
    unknown = set(schema) - _SCHEMA_KEYWORDS
    if unknown:
        raise ValueError(f"{path} has unsupported schema keywords: {sorted(unknown)}")
    declared_type = schema.get("type")
    if declared_type is not None:
        names = declared_type if isinstance(declared_type, list) else [declared_type]
        if not names or not all(isinstance(name, str) and name in _SCHEMA_TYPES for name in names):
            raise ValueError(f"{path}.type contains an unsupported type")
    else:
        names = []

    applicability = {
        "required": "object",
        "properties": "object",
        "additionalProperties": "object",
        "items": "array",
        "minItems": "array",
        "minLength": "string",
        "pattern": "string",
    }
    for keyword, required_type in applicability.items():
        if keyword in schema and required_type not in names:
            raise ValueError(
                f"{path}.{keyword} requires type {required_type!r}; "
                "otherwise the constraint would be silently inapplicable"
            )
    required = schema.get("required")
    if required is not None and (
        not isinstance(required, list)
        or not all(isinstance(name, str) and name for name in required)
        or len(required) != len(set(required))
    ):
        raise ValueError(f"{path}.required must be a unique non-empty string list")
    properties = schema.get("properties")
    if properties is not None:
        if not isinstance(properties, dict) or not all(
            isinstance(name, str) and isinstance(child, dict)
            for name, child in properties.items()
        ):
            raise ValueError(f"{path}.properties must map names to schema objects")
        for name, child in properties.items():
            _validate_schema_document(child, f"{path}.properties.{name}")
    additional = schema.get("additionalProperties")
    if additional is not None and not isinstance(additional, (bool, dict)):
        raise ValueError(f"{path}.additionalProperties must be boolean or a schema")
    if isinstance(additional, dict):
        _validate_schema_document(additional, f"{path}.additionalProperties")
    items = schema.get("items")
    if items is not None:
        if not isinstance(items, dict):
            raise ValueError(f"{path}.items must be a schema object")
        _validate_schema_document(items, f"{path}.items")
    for keyword in ("minItems", "minLength"):
        minimum = schema.get(keyword)
        if minimum is not None and (
            not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 0
        ):
            raise ValueError(f"{path}.{keyword} must be a non-negative integer")
    enum = schema.get("enum")
    if enum is not None and (not isinstance(enum, list) or not enum):
        raise ValueError(f"{path}.enum must be a non-empty list")
    pattern = schema.get("pattern")
    if pattern is not None:
        if not isinstance(pattern, str):
            raise ValueError(f"{path}.pattern must be a string")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"{path}.pattern is invalid: {exc}") from exc


def _json_equal(left: Any, right: Any) -> bool:
    # JSON booleans are a distinct type even though bool subclasses int in Python.
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key]) for key in left
        )
    return left == right


def _matches_type(value: Any, expected: str | list[str]) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    return any({
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "boolean": isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "null": value is None,
    }.get(name, False) for name in names)


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return type(value).__name__


_STRING = {"type": "string"}
_NON_EMPTY_STRING = {"type": "string", "minLength": 1}
_ENVELOPE_PROPERTIES = {
    "instruction": _STRING,
    "input": {"type": "object"},
    "context": {"type": "object"},
    "feedback": {"type": "array", "items": _STRING},
}


def _input_envelope(input_schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["instruction", "input", "context", "feedback"],
        "properties": {**_ENVELOPE_PROPERTIES, "input": input_schema},
        "additionalProperties": False,
    }


_CLAIM = {
    "type": "object",
    "required": ["entity", "relation"],
    "properties": {
        "entity": _NON_EMPTY_STRING,
        "relation": _NON_EMPTY_STRING,
        "other": _NON_EMPTY_STRING,
    },
    "additionalProperties": False,
}


def _make_builtin_executable_schemas() -> dict[str, dict[str, Any]]:
    return {
        "vdnc.text-step/v1": _input_envelope({"type": "object"}),
        "vdnc.math-expression/v1": _input_envelope({
            "type": "object",
            "required": ["expression"],
            "properties": {"expression": _NON_EMPTY_STRING},
            "additionalProperties": False,
        }),
        "vdnc.template-context/v1": _input_envelope({
            "type": "object",
            "required": ["template"],
            "properties": {"template": _NON_EMPTY_STRING},
            "additionalProperties": False,
        }),
        "vdnc.records-query/v1": _input_envelope({
            "type": "object",
            "required": ["records", "operation"],
            "properties": {
                "records": {"type": "array", "items": {"type": "object"}},
                "where": {"type": "object"},
                "operation": {
                    "type": "object",
                    "required": ["op"],
                    "properties": {
                        "op": {"type": "string", "enum": ["count", "sum", "average", "min", "max"]},
                        "field": _NON_EMPTY_STRING,
                    },
                    "additionalProperties": False,
                },
            },
            "additionalProperties": False,
        }),
        "vdnc.literal-value/v1": _input_envelope({
            "type": "object",
            "required": ["value"],
            "properties": {"value": {}},
            "additionalProperties": False,
        }),
        "vdnc.relation-claims/v1": _input_envelope({
            "type": "object",
            "required": ["source", "claims"],
            "properties": {
                "source": _NON_EMPTY_STRING,
                "claims": {"type": "array", "minItems": 1, "items": _CLAIM},
            },
            "additionalProperties": False,
        }),
        "vdnc.comparison-evidence/v1": _input_envelope({
            "type": "object",
            "required": ["source", "guard", "claims"],
            "properties": {
                "source": _NON_EMPTY_STRING,
                "guard": _NON_EMPTY_STRING,
                "claims": {"type": "array", "minItems": 1, "items": _CLAIM},
                "include_all_metrics": {"type": "boolean"},
            },
            "additionalProperties": False,
        }),
        "vdnc.sentiment-text/v1": _input_envelope({
            "type": "object",
            "required": ["text"],
            "properties": {"text": _NON_EMPTY_STRING},
            "additionalProperties": False,
        }),
        "vdnc.token-id-sequence/v1": _input_envelope({
            "type": "object",
            "required": ["token_ids"],
            "properties": {
                "token_ids": {"type": "array", "minItems": 1, "items": {"type": "integer"}}
            },
            "additionalProperties": False,
        }),
        "vdnc.text-candidate/v1": {"type": "string"},
        "vdnc.decimal-text/v1": {
            "type": "string",
            "pattern": r"-?(?:0|[1-9]\d*)(?:\.\d+)?",
        },
        "vdnc.scalar-text/v1": {"type": "string", "minLength": 1},
        "vdnc.sentiment-label/v1": {
            "type": "string",
            "enum": ["negative", "positive"],
        },
        "vdnc.sha256-text/v1": {
            "type": "string",
            "pattern": r"sha256:[0-9a-f]{64}",
        },
        "vdnc.relation-assessment/v1": {
            "type": "object",
            "required": ["status", "checks"],
            "properties": {
                "status": {"type": "string", "enum": ["supported", "contradicted", "unsupported"]},
                "checks": {"type": "array", "items": {"type": "object"}},
                "reason": {"type": "string"},
            },
            "additionalProperties": False,
        },
    }


# Backward-compatible inspection snapshot. build_default_schema_registry() does not
# trust this mutable public object; it always reconstructs a fresh canonical set.
BUILTIN_EXECUTABLE_SCHEMAS = _make_builtin_executable_schemas()

def build_default_schema_registry() -> ExecutableSchemaRegistry:
    registry = ExecutableSchemaRegistry()
    for schema_id, document in _make_builtin_executable_schemas().items():
        registry.register(schema_id, document)
    return registry
