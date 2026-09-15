from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .schema import AcceptanceRule
from .facts import FactError, parse_comparison_source, parse_quantities
from .relations import assess_relations


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    failures: tuple[str, ...] = ()
    status: str = "verified"


_NUMBER_PATTERN = re.compile(r"(?<![\d.])(?:-|−|负)?\d+(?:\.\d+)?")
_SENTENCE_PATTERN = re.compile(r"[^。！？!?]+[。！？!?]?")
_JSON_FENCE_PATTERN = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.IGNORECASE | re.DOTALL
)


def verify(
    value: Any,
    rules: tuple[AcceptanceRule, ...],
    evidence: dict[str, Any] | None = None,
) -> VerificationResult:
    failures: list[str] = []
    text = str(value)
    evidence = evidence or {}

    for rule in rules:
        if rule.type == "non_empty":
            if not text.strip():
                failures.append("结果不能为空")
        elif rule.type == "contains":
            if str(rule.value) not in text:
                failures.append(f"结果必须包含 {rule.value!r}")
        elif rule.type == "contains_all":
            if not isinstance(rule.value, list):
                failures.append("contains_all 规则需要一个列表")
            else:
                missing = [str(item) for item in rule.value if str(item) not in text]
                if missing:
                    failures.append(f"结果缺少必需内容：{missing}")
        elif rule.type == "contains_none":
            if not isinstance(rule.value, list):
                failures.append("contains_none 规则需要一个列表")
            else:
                present = [str(item) for item in rule.value if str(item) in text]
                if present:
                    failures.append(f"结果包含禁止内容：{present}")
        elif rule.type == "contains_ordered":
            if not isinstance(rule.value, list) or not rule.value:
                failures.append("contains_ordered 规则需要一个非空列表")
            else:
                position = 0
                missing = None
                for item in rule.value:
                    term = str(item)
                    found = text.find(term, position)
                    if found < 0:
                        missing = term
                        break
                    position = found + len(term)
                if missing is not None:
                    failures.append(
                        f"结果未按顺序包含所需内容：{rule.value}，缺少 {missing!r}"
                    )
        elif rule.type == "same_clause_ordered":
            if not isinstance(rule.value, list) or not rule.value:
                failures.append("same_clause_ordered 规则需要一个非空列表")
            else:
                clauses = [
                    clause.strip()
                    for clause in re.split(r"[。；;！？!?]", text)
                    if clause.strip()
                ]
                matched = False
                for clause in clauses:
                    position = 0
                    for item in rule.value:
                        term = str(item)
                        found = clause.find(term, position)
                        if found < 0:
                            break
                        position = found + len(term)
                    else:
                        matched = True
                        break
                if not matched:
                    failures.append(f"同一分句内必须按顺序包含：{rule.value}")
        elif rule.type == "relation_claim":
            if not isinstance(rule.value, dict):
                failures.append("relation_claim 规则需要对象")
            elif not _relation_claim_passes(text, rule.value):
                failures.append(
                    f"关系未验证（缺失、冲突或表达不在受支持语法内）：{rule.value}；"
                    "请用实体紧接关系结论、括号内列数值的肯定陈述，各项用分号分隔"
                )
        elif rule.type == "equals":
            expected = str(rule.value).strip()
            actual = text.strip()
            if actual != expected and not _numeric_equal(actual, expected):
                failures.append(f"结果必须等于 {rule.value!r}")
        elif rule.type == "json":
            try:
                json.loads(text)
            except (TypeError, json.JSONDecodeError):
                failures.append("结果必须是有效的 JSON")
        elif rule.type == "max_sentences":
            if not isinstance(rule.value, int) or rule.value < 1:
                failures.append("max_sentences 规则需要一个正整数")
            else:
                sentence_count = len(
                    [item for item in _SENTENCE_PATTERN.findall(text) if item.strip()]
                )
                if sentence_count > rule.value:
                    failures.append(
                        f"结果最多只能有 {rule.value} 句话，当前有 {sentence_count} 句"
                    )
        elif rule.type == "max_chars":
            if not isinstance(rule.value, int) or rule.value < 1:
                failures.append("max_chars 规则需要一个正整数")
            elif len(text.strip()) > rule.value:
                failures.append(
                    f"结果最多只能有 {rule.value} 个字符，当前有 {len(text.strip())} 个"
                )
        elif rule.type == "relations_valid":
            if (not isinstance(value, dict) or value.get("status") != "supported"
                    or not isinstance(value.get("checks"), list) or not value["checks"]
                    or not all(isinstance(c, dict) and c.get("status") == "supported" for c in value["checks"])):
                failures.append("关系前置检查未通过：" + json.dumps(value, ensure_ascii=False, default=str))
        elif rule.type == "relations_grounded":
            failures.extend(_output_relations_failures(text, rule.value, evidence))
        elif rule.type == "entity_metrics_grounded":
            failures.extend(_entity_metrics_failures(text, rule.value, evidence))
        elif rule.type == "numbers_grounded":
            output_numbers = _normalized_numbers(text)
            evidence_numbers = _numbers_in_value(evidence)
            unsupported = sorted(output_numbers - evidence_numbers)
            if unsupported:
                failures.append(
                    "结果包含经过验证的证据中不存在的数字："
                    + ", ".join(unsupported)
                )
        else:
            failures.append(f"未知的验证规则 {rule.type!r}")

    status = "verified"
    if failures:
        status = "verification_failed"
        if any(rule.type == "relations_valid" for rule in rules) and isinstance(value, dict):
            if value.get("status") == "contradicted":
                status = "contract_conflict"
            elif value.get("status") == "unsupported":
                status = "unsupported"
    return VerificationResult(passed=not failures, failures=tuple(failures), status=status)


_RELATION_PHRASES = {
    "faster": ("更快", "快", "延迟更低", "耗时更短"),
    "slower": ("更慢", "慢", "延迟更高", "耗时更长"),
    "fastest": ("最快", "延迟最低", "耗时最短"),
    "slowest": ("最慢", "延迟最高", "耗时最长"),
    "cheaper": ("更便宜", "便宜", "成本更低", "价格更低"),
    "cheapest": ("最便宜", "成本最低", "价格最低"),
    "middle_latency": (
        "延迟居中",
        "延迟时间居中",
        "延迟中等",
        "响应居中",
        "响应时间居中",
        "响应速度居中",
    ),
}


_RELATION_METRICS = {
    "faster": r"(?:响应速度|响应时间|响应|速度|延迟|耗时)?",
    "slower": r"(?:响应速度|响应时间|响应|速度|延迟|耗时)?",
    "fastest": r"(?:响应速度|响应时间|响应|速度|延迟|耗时)?",
    "slowest": r"(?:响应速度|响应时间|响应|速度|延迟|耗时)?",
    "cheaper": r"(?:价格|成本)?",
    "cheapest": r"(?:价格|成本)?",
    "middle_latency": r"",
}
_FACT_NUMBER = r"(?:-|−|负)?\d+(?:\.\d+)?"
_FACT = (
    r"(?:响应时间|响应速度|响应|延迟|耗时|每次价格|每次成本|价格|成本)?(?:为|是)?"
    + _FACT_NUMBER + r"(?:毫秒|秒|元/次|元|%|％)?"
)
_FACT_LIST = re.compile(_FACT + r"(?:[，,、；;]" + _FACT + r")*")
_CLAIM_HEAD = re.compile(r"(?:方案)?(?P<entity>[A-Z])(?:的)?(?P<predicate>.+)")


def _split_relation_clauses(text: str) -> list[str] | None:
    clauses, current, depth = [], [], 0
    pairs = {"（": "）", "(": ")"}
    closing = set(pairs.values())
    stack = []
    for index, char in enumerate(text):
        if char in pairs:
            stack.append(pairs[char])
            depth += 1
        elif char in closing:
            if not stack or stack.pop() != char:
                return None
            depth -= 1
        separator = depth == 0 and (
            char in "。；;" or (
                char in "，," and re.match(r"(?:方案)?[A-Z]", text[index + 1:]) is not None
            )
        )
        if separator:
            if current:
                clauses.append("".join(current))
                current = []
        else:
            current.append(char)
    if stack:
        return None
    if current:
        clauses.append("".join(current))
    return clauses


def _parse_relation_output(text: str) -> list[tuple[str, set[str], str | None]] | None:
    """Recognize a bounded affirmative language, not arbitrary semantic truth.

    Full consumption is deliberate: substring matching cannot distinguish claims
    from negation, quotations, questions, or another entity's predicate. Numeric
    annotations are syntax-checked here; their entity binding is a separate rule.
    """
    compact = re.sub(r"\s+", "", text)
    # A comma separates claims only before a new subject; annotation commas stay.
    clauses = _split_relation_clauses(compact)
    if clauses is None:
        return None
    parsed = []
    for clause in filter(None, clauses):
        annotation = None
        # Permit a single parenthesized list of factual quantities at the end.
        if "（" in clause or "(" in clause:
            annotated = re.fullmatch(r"([^（(]+)(?:（([^（）()]*)）|\(([^（）()]*)\))", clause)
            if annotated is None:
                return None
            if _FACT_LIST.fullmatch(annotated.group(2) or annotated.group(3) or "") is None:
                return None
            annotation = annotated.group(2) or annotated.group(3)
            clause = annotated.group(1)
        match = _CLAIM_HEAD.fullmatch(clause)
        if match is None:
            return None
        predicate = match.group("predicate")
        recognized = {
            name for name, phrases in _RELATION_PHRASES.items()
            if re.fullmatch(
                _RELATION_METRICS[name] + r"(?:是)?(?:"
                + "|".join(re.escape(p) for p in phrases) + r")",
                predicate,
            )
        }
        if not recognized:
            return None
        parsed.append((match.group("entity"), recognized, annotation))
    return parsed or None


def _relation_claim_passes(text: str, value: dict[str, Any]) -> bool:
    entity, relation = value.get("entity"), value.get("relation")
    if not isinstance(entity, str) or not isinstance(relation, str):
        return False
    if relation not in _RELATION_PHRASES:
        return False
    parsed = _parse_relation_output(text)
    if parsed is None:
        return False
    claims = {(subject, name) for subject, names, _ in parsed for name in names}
    opposites = {
        "faster": {"slower", "slowest"},
        "slower": {"faster", "fastest"},
        "fastest": {"slower", "slowest", "middle_latency"},
        "slowest": {"faster", "fastest", "middle_latency"},
        "middle_latency": {"fastest", "slowest"},
    }
    if any((entity, other) in claims for other in opposites.get(relation, set())):
        return False
    return (entity, relation) in claims


def _entity_metrics_failures(text: str, value: Any, evidence: dict[str, Any]) -> list[str]:
    if (not isinstance(value, dict) or not isinstance(value.get("source"), str)
            or type(value.get("require_all", False)) is not bool):
        return ["entity_metrics_grounded 需要 source 和布尔 require_all"]
    source = evidence.get(value["source"])
    if not isinstance(source, dict) or not isinstance(source.get("output"), str):
        return [f"缺少指定依赖的文本证据：{value['source']}"]
    try:
        expected = parse_comparison_source(source["output"])
        parsed = _parse_relation_output(text)
        if parsed is None:
            raise FactError("成稿不在实体关系及括号数值语法内")
        actual = {}
        entities = {entity for entity, _ in expected}
        for entity, _, annotation in parsed:
            if entity not in entities:
                raise FactError(f"证据中没有实体：{entity}")
            if annotation is None:
                continue
            for metric, quantity in parse_quantities(annotation).items():
                key = (entity, metric)
                if key in actual:
                    raise FactError(f"成稿重复声明：{entity}/{metric}")
                actual[key] = quantity
        failures = []
        for key, quantity in actual.items():
            reference = expected.get(key)
            if quantity != reference:
                wanted = "未提供该指标" if reference is None else f"{reference.value}{reference.unit}"
                failures.append(
                    f"实体数值绑定不符：{key[0]}/{key[1]} 应为 {wanted}，"
                    f"实际为 {quantity.value}{quantity.unit}"
                )
        if value.get("require_all", False):
            missing = sorted(set(expected) - set(actual))
            if missing:
                failures.append(f"成稿缺少实体指标：{missing}")
        return failures
    except FactError as exc:
        return [f"实体数值未验证：{exc}"]


def _output_relations_failures(text: str, value: Any, evidence: dict[str, Any]) -> list[str]:
    if not isinstance(value, dict) or not isinstance(value.get("source"), str):
        return ["relations_grounded 需要 source"]
    source = evidence.get(value["source"])
    if not isinstance(source, dict) or not isinstance(source.get("output"), str):
        return ["缺少关系验证的指定文本证据"]
    contracts = value.get("claims", [])
    if (not isinstance(contracts, list) or not contracts
            or not all(isinstance(c, dict) for c in contracts)):
        return ["relations_grounded 的 claims 必须是非空对象列表"]
    parsed = _parse_relation_output(text)
    if parsed is None:
        return ["无法从成稿解析肯定关系"]
    claims = []
    for entity, names, _ in parsed:
        for name in sorted(names):
            claim = {"entity": entity, "relation": name}
            matches = [c for c in contracts if c.get("entity") == entity and c.get("relation") == name]
            if any("other" in c for c in matches):
                peers = [c.get("other") for c in matches]
                if not all(isinstance(p, str) and p == peers[0] for p in peers):
                    return ["成稿中的比较级对应多个或无效比较对象"]
                claim["other"] = peers[0]
            claims.append(claim)
    assessment = assess_relations(source["output"], claims)
    if assessment["status"] != "supported":
        return ["成稿关系不受证据支持：" + json.dumps(assessment, ensure_ascii=False)]
    return []


def normalize_for_rules(value: Any, rules: tuple[AcceptanceRule, ...]) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if any(rule.type == "json" for rule in rules):
        fenced = _JSON_FENCE_PATTERN.fullmatch(text)
        if fenced is not None:
            candidate = fenced.group(1).strip()
            try:
                json.loads(candidate)
            except json.JSONDecodeError:
                pass
            else:
                text = candidate

    if any(rule.type == "max_sentences" and rule.value == 1 for rule in rules):
        punctuation = [index for index, char in enumerate(text) if char in "。！？!? "]
        for index in punctuation:
            if text[index] not in "。！？!?":
                continue
            head = text[: index + 1].strip()
            tail = text[index + 1 :].strip()
            if tail and re.fullmatch(r"[\s\d.%％+\-/−负]+", tail):
                if _normalized_numbers(tail) <= _normalized_numbers(head):
                    text = head
                    break
    return text


def _normalized_numbers(text: str) -> set[str]:
    normalized: set[str] = set()
    for match in _NUMBER_PATTERN.findall(text):
        try:
            decimal_text = match.replace("−", "-").replace("负", "-")
            normalized.add(str(Decimal(decimal_text).normalize()))
        except InvalidOperation:
            continue
    return normalized


def _numeric_equal(left: str, right: str) -> bool:
    if _NUMBER_PATTERN.fullmatch(left) is None or _NUMBER_PATTERN.fullmatch(right) is None:
        return False
    try:
        return Decimal(left) == Decimal(right)
    except InvalidOperation:
        return False


def _numbers_in_value(value: Any) -> set[str]:
    if isinstance(value, dict):
        found: set[str] = set()
        for item in value.values():
            found.update(_numbers_in_value(item))
        return found
    if isinstance(value, (list, tuple, set)):
        found = set()
        for item in value:
            found.update(_numbers_in_value(item))
        return found
    return _normalized_numbers(str(value))
