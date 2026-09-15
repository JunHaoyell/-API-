"""Bounded comparison facts, normalized by dimension rather than number spelling."""
from dataclasses import dataclass
from decimal import Decimal
import re


class FactError(ValueError):
    pass


@dataclass(frozen=True)
class Quantity:
    metric: str
    value: Decimal
    unit: str


_QUANTITY = re.compile(
    r"(?P<label>响应时间|响应|延迟|耗时|每次价格|每次成本|价格|成本)?(?:为|是)?"
    r"(?P<number>\d+(?:\.\d+)?)(?P<unit>毫秒|秒|元/次|元)"
)


def parse_quantities(text: str) -> dict[str, Quantity]:
    result = {}
    for item in re.split(r"[，,、]", text):
        match = _QUANTITY.fullmatch(item)
        if match is None:
            raise FactError(f"无法解析带单位的指标：{item!r}")
        label, unit = match.group("label"), match.group("unit")
        metric = "price" if unit in {"元", "元/次"} else "latency"
        if label is not None:
            declared = "price" if label in {"价格", "成本", "每次价格", "每次成本"} else "latency"
            if declared != metric:
                raise FactError(f"指标与单位不一致：{item}")
        if metric == "price" and (unit == "元/次" or label in {"每次价格", "每次成本"}):
            metric = "price_per_call"
        if metric in result:
            raise FactError(f"同一实体重复声明指标：{metric}")
        number = Decimal(match.group("number"))
        if unit == "秒":
            parts = number.as_tuple()
            number = Decimal((parts.sign, parts.digits, parts.exponent + 3))
        canonical_unit = {"price": "元", "price_per_call": "元/次", "latency": "毫秒"}[metric]
        result[metric] = Quantity(metric, number, canonical_unit)
    return result


def parse_comparison_source(text: str) -> dict[tuple[str, str], Quantity]:
    if not isinstance(text, str):
        raise FactError("比较证据必须是文本")
    compact = re.sub(r"\s+", "", text)
    result = {}
    entities = set()
    for clause in filter(None, re.split(r"[。；;]", compact)):
        match = re.fullmatch(r"(?:方案)?([A-Z])(?:的)?(.+)", clause)
        if match is None:
            raise FactError(f"无法解析实体事实：{clause!r}")
        entity = match.group(1)
        if entity in entities:
            raise FactError(f"证据重复声明实体：{entity}")
        entities.add(entity)
        for metric, quantity in parse_quantities(match.group(2)).items():
            result[entity, metric] = quantity
    if not result:
        raise FactError("比较证据为空")
    return result
