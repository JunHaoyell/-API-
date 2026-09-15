"""Deterministic source/contract checks before neural generation."""
from typing import Any

from .facts import FactError, parse_comparison_source


_OUTPUT_LABELS = {
    "faster": "更快", "slower": "更慢", "fastest": "最快", "slowest": "最慢",
    "cheaper": "更便宜", "cheapest": "最便宜", "middle_latency": "延迟居中",
}
_METRIC_LABELS = {"latency": "延迟", "price": "价格", "price_per_call": "成本"}


def assess_relations(source: str, claims: Any) -> dict[str, Any]:
    if not isinstance(claims, list) or not claims:
        return {"status": "unsupported", "checks": [], "reason": "需要非空关系契约列表"}
    try:
        facts = parse_comparison_source(source)
    except FactError as exc:
        return {"status": "unsupported", "checks": [], "reason": str(exc)}
    checks = [_assess_claim(facts, claim) for claim in claims]
    status = "supported" if all(c["status"] == "supported" for c in checks) else (
        "contradicted" if any(c["status"] == "contradicted" for c in checks) else "unsupported"
    )
    return {"status": status, "checks": checks}


def render_comparison(source: str, claims: Any, include_all_metrics: bool = True) -> str:
    assessment = assess_relations(source, claims)
    if assessment["status"] != "supported":
        raise ValueError("关系契约未获得证据支持")
    facts = parse_comparison_source(source)
    parts = []
    for claim in claims:
        entity, relation = claim["entity"], claim["relation"]
        head = entity + _OUTPUT_LABELS[relation]
        if include_all_metrics:
            annotations = []
            for metric in ("latency", "price", "price_per_call"):
                quantity = facts.get((entity, metric))
                if quantity is not None:
                    annotations.append(
                        _METRIC_LABELS[metric] + format(quantity.value, "f") + quantity.unit
                    )
            if annotations:
                head += "（" + "，".join(annotations) + "）"
        parts.append(head)
    return "；".join(parts) + "。"


def _assess_claim(facts: dict, claim: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"claim": claim, "status": "unsupported"}

    def finish(status: str, reason: str):
        return {**result, "status": status, "reason": reason}

    if not isinstance(claim, dict):
        return finish("unsupported", "关系契约必须是对象")
    entity, relation = claim.get("entity"), claim.get("relation")
    supported = {"fastest", "slowest", "cheapest", "middle_latency", "faster", "slower", "cheaper"}
    if not isinstance(entity, str) or not isinstance(relation, str) or relation not in supported:
        return finish("unsupported", "未知实体格式或关系类型")
    if set(claim) - {"entity", "relation", "other"}:
        return finish("unsupported", "不支持的契约字段，不能忽略其语义")
    entities = {e for e, _ in facts}
    if entity not in entities:
        return finish("unsupported", "目标实体不在证据中")
    comparative = relation in {"faster", "slower", "cheaper"}
    if comparative:
        other = claim.get("other")
        if other is None:
            if len(entities) != 2:
                return finish("unsupported", "比较级需要明确比较对象，或恰好两个实体")
            other = next(iter(entities - {entity}))
        if not isinstance(other, str) or other not in entities or other == entity:
            return finish("unsupported", "比较对象不存在或与目标相同")
        domain = {entity, other}
    else:
        if "other" in claim:
            return finish("unsupported", "最高级和居中关系使用整个证据集合，不能带 other")
        domain = entities
    if len(domain) < 2:
        return finish("unsupported", "比较集合至少需要两个实体")
    if relation in {"cheapest", "cheaper"}:
        metrics = {m for e, m in facts if e in domain and m in {"price", "price_per_call"}}
        if len(metrics) != 1:
            return finish("unsupported", "价格计量范围缺失、混合或不唯一")
        metric = next(iter(metrics))
    else:
        metric = "latency"
    if any((e, metric) not in facts for e in domain):
        return finish("unsupported", "比较集合中的实体缺少同类型指标")
    values = {e: facts[e, metric].value for e in sorted(domain)}
    result.update(metric=metric, unit=facts[entity, metric].unit,
                  values={e: format(v, "f") for e, v in values.items()})
    actual = values[entity]
    if comparative:
        expected = actual > values[other] if relation == "slower" else actual < values[other]
    elif relation == "middle_latency":
        if len(values) != 3 or len(set(values.values())) != 3:
            return finish("unsupported", "居中仅支持三个值各异的实体")
        expected = actual == sorted(values.values())[1]
    else:
        extreme = max(values.values()) if relation == "slowest" else min(values.values())
        if actual == extreme and sum(v == extreme for v in values.values()) > 1:
            return finish("unsupported", "极值并列；当前契约未定义并列结论")
        expected = actual == extreme
    return finish("supported" if expected else "contradicted",
                  "类型化证据支持关系" if expected else "类型化证据与要求的关系矛盾")
