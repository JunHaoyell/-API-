from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Sequence

from .schema import AcceptanceRule


_ARITHMETIC_PATTERN = re.compile(
    r"(-?\d+(?:\.\d+)?)"
    r"(乘以|乘|×|[xX*]|加上|加|\+|减去|减|-|除以|除|÷|/)"
    r"(-?\d+(?:\.\d+)?)"
)
_RELATION_ENTITY_PATTERN = re.compile(
    r"(?<![A-Za-z])(?:方案)?([A-Z])(?=(?:比|与|和|延迟|成本|价格|速度|准确率|吞吐量|为|最|更|慢|快|贵|便宜|的))"
)
_RELATION_TERMS = (
    "最快",
    "最慢",
    "最便宜",
    "最贵",
    "最高",
    "最低",
    "最大",
    "最小",
    "居中",
    "更快",
    "更慢",
    "更便宜",
    "更贵",
    "高于",
    "低于",
    "优于",
    "便宜",
    "昂贵",
    "更高",
    "更低",
    "较快",
    "较慢",
    "fastest",
    "slowest",
    "cheapest",
    "most expensive",
    "middle",
    "higher",
    "lower",
)
_RANKING_TERMS = ("从低到高", "从高到低", "升序", "降序", "排序", "排列", "rank")
_CHINESE_OPTION_PATTERN = re.compile(r"方案([一二三四五六七八九十]+)")
_SYMBOLIC_ENTITY_PATTERN = re.compile(r"[甲乙丙丁戊己庚辛壬癸]")


@dataclass(frozen=True)
class RoutingDecision:
    use_vm: bool
    reason: str


@dataclass(frozen=True)
class OutcomeRoutingDecision:
    action: Literal["complete", "retry", "fallback", "stop"]
    reason: str


class OutcomeRouter:
    """Map a verified execution outcome to one bounded runtime action."""

    @staticmethod
    def decide(
        outcome: str,
        *,
        attempts_remaining: bool,
        fallback_available: bool,
    ) -> OutcomeRoutingDecision:
        if outcome == "verified":
            return OutcomeRoutingDecision("complete", "候选已经通过原步骤验收契约")
        if outcome == "verification_failed":
            if attempts_remaining:
                return OutcomeRoutingDecision("retry", "先用当前能力修复未通过的候选")
            if fallback_available:
                return OutcomeRoutingDecision("fallback", "当前能力的验证预算已耗尽")
            return OutcomeRoutingDecision("stop", "验证预算已耗尽且没有替代能力")
        if outcome in {"unsupported", "capability_error"}:
            if fallback_available:
                return OutcomeRoutingDecision("fallback", "当前能力不能完成同一契约")
            return OutcomeRoutingDecision("stop", "当前能力不能完成契约且没有替代能力")
        if outcome == "output_schema_failed":
            if fallback_available:
                return OutcomeRoutingDecision("fallback", "当前能力返回了违反输出 Schema 的值")
            return OutcomeRoutingDecision("stop", "输出违反 Schema 且没有替代能力")
        if outcome == "input_schema_failed":
            return OutcomeRoutingDecision("stop", "步骤输入违反契约，禁止更换能力绕过")
        if outcome == "schema_unavailable":
            return OutcomeRoutingDecision("stop", "契约引用的可执行 Schema 未安装")
        if outcome in {"verifier_unavailable", "verifier_binding_mismatch", "verifier_error"}:
            if fallback_available:
                return OutcomeRoutingDecision("fallback", "当前能力的验证器不可用或执行失败")
            return OutcomeRoutingDecision("stop", "验证器不可用且没有可信替代能力")
        if outcome == "verifier_policy_failed":
            return OutcomeRoutingDecision("stop", "步骤验收规则不满足绑定 verifier profile，禁止通过换能力绕过")
        if outcome == "implementation_manifest_required":
            return OutcomeRoutingDecision("stop", "artifact 实现缺少调用方绑定的 implementation manifest，禁止通过换实现绕过")
        if outcome in {
            "implementation_manifest_missing",
            "implementation_manifest_mismatch",
            "implementation_capability_mismatch",
            "artifact_unavailable",
            "artifact_integrity_failed",
            "artifact_loader_unavailable",
            "artifact_loader_error",
            "artifact_source_unavailable",
            "artifact_acquisition_interrupted",
            "artifact_acquisition_integrity_failed",
            "publisher_chain_missing",
            "publisher_chain_malformed",
            "publisher_key_untrusted",
            "publisher_key_revoked",
            "publisher_signature_malformed",
            "publisher_signature_invalid",
            "publisher_signature_type_mismatch",
            "publisher_signature_digest_mismatch",
            "publisher_chain_mismatch",
            "publisher_release_missing",
            "publisher_release_policy_invalid",
            "publisher_release_digest_mismatch",
            "publisher_release_implementation_mismatch",
            "publisher_release_publisher_mismatch",
            "publisher_release_scope_mismatch",
            "publisher_release_signature_invalid",
            "publisher_release_malformed",
            "publisher_release_rollback",
            "publisher_release_equivocation",
            "publisher_freshness_state_invalid",
            "runtime_budget_profile_missing",
            "runtime_budget_binding_mismatch",
            "runtime_budget_release_mismatch",
            "runtime_budget_publisher_mismatch",
            "runtime_measurement_unavailable",
            "runtime_measurement_invalid",
            "runtime_budget_exceeded",
            "isolated_worker_unavailable",
            "isolated_worker_policy_invalid",
            "isolated_worker_memory_exceeded",
            "isolated_worker_timeout",
            "isolated_worker_cpu_exceeded",
            "isolated_worker_crashed",
            "isolated_worker_protocol_error",
            "isolated_worker_io_denied",
            "isolated_worker_zero_copy_unavailable",
            "isolated_worker_artifact_identity_failed",
        }:
            if fallback_available:
                return OutcomeRoutingDecision("fallback", "当前实现的 artifact 身份或加载边界不可验证，切换到另一已绑定实现")
            return OutcomeRoutingDecision("stop", "当前实现的 artifact 身份或加载边界不可验证且没有可信替代实现")
        if outcome == "contract_conflict":
            return OutcomeRoutingDecision("stop", "证据与契约矛盾，禁止更换能力绕过")
        return OutcomeRoutingDecision("stop", "未知或意外结果必须保守停止")


class DifficultyRouter:
    """Cheap baseline router that avoids spending a model call on routing."""

    @staticmethod
    def decide(user_request: str) -> RoutingDecision:
        compact = "".join(user_request.split())
        match = _ARITHMETIC_PATTERN.search(compact)
        if match is None:
            return RoutingDecision(True, "任务无法由确定性算术解析器覆盖")

        left, operation, right = match.groups()
        if "." in left or "." in right:
            return RoutingDecision(True, "小数计算需要精确工具")

        left_digits = len(left.lstrip("-"))
        right_digits = len(right.lstrip("-"))
        multiplication = operation in {"乘以", "乘", "×", "x", "X", "*"}
        if multiplication and max(left_digits, right_digits) >= 3:
            return RoutingDecision(True, "大数乘法错误风险较高")
        if max(left_digits, right_digits) >= 6:
            return RoutingDecision(True, "大数计算或表达错误风险较高")
        return RoutingDecision(False, "基础算术可先直接回答")


class ContractRiskRouter:
    """Routes tasks using constraints already present in the executable contract."""

    @staticmethod
    def decide(acceptance: Sequence[AcceptanceRule]) -> RoutingDecision:
        relation_rules = sum(
            rule.type in {"same_clause_ordered", "relation_claim"}
            for rule in acceptance
        )
        if relation_rules >= 2:
            return RoutingDecision(
                True,
                "多个实体关系必须分别绑定，直接生成容易发生关系串接错误",
            )
        return RoutingDecision(False, "约束可由生成后验证与确定性规范化低成本处理")


class RequestRiskRouter:
    """Detects relation-binding risk from the original request only."""

    @staticmethod
    def decide(user_request: str) -> RoutingDecision:
        compact = "".join(user_request.split())
        lowered = compact.lower()
        entity_count = RequestRiskRouter._entity_count(user_request, compact)
        relations = {term for term in _RELATION_TERMS if term in lowered}
        ranking = any(term in lowered for term in _RANKING_TERMS)
        comparison_chain = compact.count("比") >= 2
        if entity_count >= 2 and (
            len(relations) >= 2 or comparison_chain or (entity_count >= 3 and ranking)
        ):
            return RoutingDecision(
                True,
                "原始请求包含多个实体和多个比较关系，存在关系绑定风险",
            )
        return RoutingDecision(False, "原始请求未显示高密度关系绑定风险")

    @staticmethod
    def _entity_count(user_request: str, compact: str) -> int:
        counts = [
            len(set(_RELATION_ENTITY_PATTERN.findall(compact))),
            len(set(_CHINESE_OPTION_PATTERN.findall(compact))),
            len(set(_SYMBOLIC_ENTITY_PATTERN.findall(compact))),
        ]

        chinese_list = re.search(r"比较([^：:；;]+)[：:；;]", compact)
        if chinese_list:
            items = re.split(r"、|和|与|,|，", chinese_list.group(1))
            counts.append(len([item for item in items if item]))

        english_list = re.search(
            r"\bcompare\s+(.+?)(?:;|:)", user_request, flags=re.IGNORECASE
        )
        if english_list:
            items = re.split(
                r"\s*(?:,|\band\b)\s*",
                english_list.group(1),
                flags=re.IGNORECASE,
            )
            counts.append(len([item for item in items if item]))
        return max(counts, default=0)
