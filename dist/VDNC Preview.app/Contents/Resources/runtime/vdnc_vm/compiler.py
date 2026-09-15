from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Any, Protocol

from .schema import AcceptanceRule, ProgramError, TaskProgram
from .contracts import BUILTIN_CONTRACTS
from .manifests import BUILTIN_MANIFESTS
from .relations import assess_relations, render_comparison
from .verification import verify


class CompilerBackend(Protocol):
    def generate_prompt(self, prompt: str) -> str:
        """Generate task bytecode from a compiler prompt."""


class CompilationFailed(RuntimeError):
    pass


@dataclass
class SemanticCompiler:
    backend: CompilerBackend
    max_attempts: int = 3
    max_steps: int = 12
    allowed_capabilities: tuple[str, ...] = (
        "model.text",
        "tool.math",
        "tool.template",
        "tool.records",
        "tool.literal",
        "tool.relations",
        "tool.comparison_text",
    )

    RECORD_QUERY_SCHEMA = {
        "type": "object",
        "properties": {
            "records": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
            },
            "where": {"type": "object"},
            "operation": {
                "type": "object",
                "properties": {
                    "op": {
                        "type": "string",
                        "enum": ["count", "sum", "average", "min", "max"],
                    },
                    "field": {"type": "string"},
                },
                "required": ["op", "field"],
                "additionalProperties": False,
            },
            "answer_prefix": {"type": "string"},
            "answer_suffix": {"type": "string"},
        },
        "required": [
            "records",
            "where",
            "operation",
            "answer_prefix",
            "answer_suffix",
        ],
        "additionalProperties": False,
    }

    def compile(self, user_request: str) -> TaskProgram:
        if not user_request.strip():
            raise CompilationFailed("用户任务不能为空")

        deterministic = self._compile_deterministic(user_request)
        if deterministic is not None:
            return self._attach_builtin_contracts(deterministic)

        deterministic_records = self._compile_deterministic_records(user_request)
        if deterministic_records is not None:
            return self._attach_builtin_contracts(deterministic_records)

        deterministic_writing = self._compile_grounded_writing(user_request)
        if deterministic_writing is not None:
            return self._attach_builtin_contracts(deterministic_writing)

        if self._looks_like_record_query(user_request):
            return self._attach_builtin_contracts(
                self._compile_record_query(user_request)
            )

        feedback = ""
        last_error = ""
        for _ in range(self.max_attempts):
            raw = self.backend.generate_prompt(self._prompt(user_request, feedback))
            try:
                data = self._extract_json_object(raw)
                program = self._attach_builtin_contracts(TaskProgram.from_dict(data))
                self._validate_policy(program, user_request)
                return program
            except (json.JSONDecodeError, ProgramError, CompilationFailed) as exc:
                last_error = str(exc)
                feedback = f"上一次编译无效：{last_error}。请重新输出完整 JSON。"

        raise CompilationFailed(
            f"语义编译在 {self.max_attempts} 次尝试后失败：{last_error}"
        )

    @staticmethod
    def _attach_builtin_contracts(program: TaskProgram) -> TaskProgram:
        return replace(
            program,
            steps=tuple(
                replace(
                    step,
                    capability_contract=(
                        step.capability_contract
                        or BUILTIN_CONTRACTS.get(step.capability)
                    ),
                    capability_manifest=(
                        step.capability_manifest
                        or BUILTIN_MANIFESTS.get(step.capability)
                    ),
                )
                for step in program.steps
            ),
        )

    def _compile_grounded_writing(self, user_request: str) -> TaskProgram | None:
        if not any(
            marker in user_request
            for marker in (
                "必须", "不得", "只输出", "只返回", "仅返回", "需", "应保留",
                "请保留", "不要", "最多", "以内", "字段使用",
            )
        ):
            return None
        if not any(
            marker in user_request
            for marker in (
                "记录：", "记录:", "资料：", "资料:", "事实：", "事实:",
                "信息：", "信息:", "数据：", "数据:",
                "方案A", "方案：A", "方案:A", "根据数据", "工单",
            )
        ):
            return None

        evidence = self._extract_writing_evidence(user_request)
        if not evidence:
            return None

        acceptance: list[dict[str, Any]] = [{"type": "non_empty"}]
        if "JSON" in user_request and any(
            marker in user_request for marker in ("只输出", "只返回", "仅返回", "提取")
        ):
            acceptance.append({"type": "json"})

        required = self._extract_required_terms(user_request, evidence)
        if required:
            acceptance.append({"type": "contains_all", "value": required})

        forbidden = self._extract_forbidden_terms(user_request)
        if forbidden:
            acceptance.append({"type": "contains_none", "value": forbidden})

        relation_rules = self._extract_relation_rules(user_request)
        acceptance.extend(relation_rules)
        if relation_rules:
            # Typed comparison validation replaces the number-set rule so valid
            # unit conversion is not rejected by a different numeric spelling.
            evidence_numbers = set(self._number_strings(evidence))
            require_all = bool(evidence_numbers) and evidence_numbers <= set(required)
            if require_all:
                # Required quantities now have typed coverage; keep nonnumeric
                # textual obligations, but do not also demand raw digit strings.
                for rule in acceptance:
                    if rule["type"] == "contains_all":
                        rule["value"] = [term for term in rule["value"] if term not in evidence_numbers]
                acceptance = [rule for rule in acceptance
                              if rule["type"] != "contains_all" or rule["value"]]
            acceptance.append({
                "type": "entity_metrics_grounded",
                "value": {"source": "evidence", "require_all": require_all},
            })
            acceptance.append({
                "type": "relations_grounded",
                "value": {"source": "evidence", "claims": [r["value"] for r in relation_rules]},
            })
        else:
            acceptance.append({"type": "numbers_grounded"})

        sentence_limit = self._extract_sentence_limit(user_request)
        if sentence_limit is not None:
            acceptance.append({"type": "max_sentences", "value": sentence_limit})
        chars = re.search(
            r"(?:不超过\s*(\d+)\s*个字符|最多\s*(\d+)\s*字|"
            r"限\s*(\d+)\s*字|控制在\s*(\d+)\s*字以内)",
            user_request,
        )
        if chars:
            limit = next(group for group in chars.groups() if group is not None)
            acceptance.append({"type": "max_chars", "value": int(limit)})

        claims = [rule["value"] for rule in relation_rules]
        deterministic_comparison = False
        if relation_rules and assess_relations(evidence, claims)["status"] == "supported":
            try:
                candidate = render_comparison(evidence, claims, include_all_metrics=True)
                candidate_rules = tuple(AcceptanceRule.from_dict(rule) for rule in acceptance)
                deterministic_comparison = verify(
                    candidate, candidate_rules, {"evidence": {"output": evidence}}
                ).passed
            except (ValueError, ProgramError):
                deterministic_comparison = False

        steps: list[dict[str, Any]] = [
            {
                "id": "evidence",
                "capability": "tool.literal",
                "instruction": "保存用户提供的事实证据",
                "input": {"value": evidence},
                "max_attempts": 1,
                "acceptance": [{"type": "non_empty"}],
            }
        ]
        write_dependencies = ["evidence"]
        if relation_rules:
            steps.append({
                "id": "relation_guard", "capability": "tool.relations",
                "instruction": "生成前根据证据检查关系契约；冲突或不支持时停止",
                "input": {"source": "evidence", "claims": [r["value"] for r in relation_rules]},
                "depends_on": ["evidence"], "max_attempts": 1,
                "acceptance": [{"type": "relations_valid"}],
            })
            write_dependencies.append("relation_guard")
            if not deterministic_comparison:
                for index, (metric, expression, expected) in enumerate(
                    self._comparison_derivations(evidence), start=1
                ):
                    step_id = f"derived_{index}"
                    steps.append(
                        {
                            "id": step_id,
                            "capability": "tool.math",
                            "instruction": f"确定性计算两个方案的{metric}差值",
                            "input": {"expression": expression},
                            "depends_on": ["relation_guard"],
                            "control_dependencies": ["relation_guard"],
                            "max_attempts": 1,
                            "acceptance": [{"type": "equals", "value": expected}],
                        }
                    )
                    write_dependencies.append(step_id)
        steps.append(
            {
                "id": "write",
                "capability": "tool.comparison_text" if deterministic_comparison else "model.text",
                "instruction": user_request.strip(),
                "depends_on": write_dependencies,
                "control_dependencies": (["relation_guard"] if relation_rules else []),
                "input": ({"source": "evidence", "guard": "relation_guard", "claims": claims,
                           "include_all_metrics": True} if deterministic_comparison else {}),
                "max_attempts": 1 if deterministic_comparison else 2,
                "acceptance": acceptance,
            }
        )

        program = TaskProgram.from_dict(
            {
                "version": "0.1",
                "goal": user_request.strip(),
                "final_step": "write",
                "steps": steps,
            }
        )
        self._validate_policy(program, user_request)
        return program

    @staticmethod
    def _extract_writing_evidence(user_request: str) -> str | None:
        source = re.search(r"(?:记录|资料|事实|信息|数据)[：:]\s*(.+)", user_request)
        if source:
            evidence = source.group(1)
        else:
            comparison = re.search(r"((?:方案)?A(?:延迟|成本|价格).+)", user_request)
            ticket = re.search(r"(工单[A-Z]-\d+.+)", user_request)
            match = comparison or ticket
            if match is None:
                return None
            evidence = match.group(1)

        boundary = re.search(
            r"[。；;](?:(?:摘要|JSON|成稿|回复|结论)?(?:必须|需|应|请)|"
            r"只报告|不得|不要|不能|字段)",
            evidence,
        )
        if boundary:
            evidence = evidence[: boundary.start()]
        return evidence.strip(" ，,。；;") or None

    @classmethod
    def _extract_required_terms(cls, user_request: str, evidence: str) -> list[str]:
        terms: list[str] = []
        if re.search(r"全部[一二两三四五六七八九十\d]+个数字", user_request):
            terms.extend(cls._number_strings(evidence))
        if re.search(r"[一二两三四五六七八九十\d]+个数值.*(?:保留|包含)", user_request):
            terms.extend(cls._number_strings(evidence))
        if "两个百分比" in user_request:
            terms.extend(re.findall(r"\d+(?:\.\d+)?(?=%|％)", evidence))

        match = re.search(
            r"(?:摘要|JSON|成稿|回复)?"
            r"(?:必须包含|需提到|请保留|应保留|需带上)"
            r"(.+?)(?:，并明确|，不得|；不得|不得|；不要|不要|[。；;]|$)",
            user_request,
        )
        if match:
            clause = re.sub(
                r"全部[一二两三四五六七八九十\d]+个数字(?:及对应值)?",
                "",
                match.group(1),
            )
            clause = clause.replace("两个百分比", "")
            clause = re.sub(r"[一二两三四五六七八九十\d]+个字段及对应值", "", clause)
            for item in re.split(r"、|，|,|和", clause):
                cleaned = item.strip(" “”。；;及")
                if cleaned:
                    terms.append(cleaned)

        if "JSON必须包含" in user_request:
            fields = re.search(r"JSON必须包含(.+?)(?:四个|三个|五个|\d+个)字段", user_request)
            if fields:
                terms.extend(
                    item.strip()
                    for item in re.split(r"、|，|,|和", fields.group(1))
                    if item.strip()
                )
            values = re.search(
                r"订单号([^，,]+)[，,]客户([^，,]+)[，,]金额([^元，,]+)元[，,]状态([^。；;]+)",
                evidence,
            )
            if values:
                terms.extend(value.strip() for value in values.groups())

        fields = re.search(r"字段(?:使用|为)(.+?)(?:[。；;]|$)", user_request)
        if fields:
            terms.extend(
                item.strip()
                for item in re.split(r"、|，|,|和", fields.group(1))
                if item.strip()
            )
            for label in ("票据号", "负责人", "优先级", "工时"):
                value = re.search(label + r"([^，,。；;]+)", evidence)
                if value:
                    terms.append(value.group(1).strip())

        return list(dict.fromkeys(term for term in terms if term))

    @staticmethod
    def _extract_forbidden_terms(user_request: str) -> list[str]:
        terms: list[str] = []
        forbidden_number = re.search(r"不得出现\s*([^，。；;]+)", user_request)
        if forbidden_number:
            raw = forbidden_number.group(1).strip()
            numbers = re.findall(r"\d+(?:\.\d+)?", raw)
            terms.extend(numbers or [raw])

        cause = re.search(r"不得声称(.+?)导致问题", user_request)
        if cause:
            for item in re.split(r"或|、|，|,", cause.group(1)):
                entity = item.strip()
                if entity:
                    terms.extend((entity + "导致", "根因是" + entity))

        prohibited = re.search(r"不得说(.+?)(?:[。；;]|$)", user_request)
        if prohibited:
            terms.extend(
                item.strip()
                for item in re.split(r"或|、|，|,", prohibited.group(1))
                if item.strip()
            )
        natural_prohibition = re.search(
            r"不要(?:断言|声称|承诺|提及)?(.+?)(?:[。；;]|$)", user_request
        )
        if natural_prohibition:
            phrase = natural_prohibition.group(1).strip()
            if phrase:
                terms.append(phrase)
                if "引发" in phrase:
                    terms.append(phrase.replace("引发", "导致"))
        return list(dict.fromkeys(terms))

    @staticmethod
    def _extract_relation_rules(user_request: str) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        pattern = re.compile(
            r"(?:方案)?([A-Z])[^、，。；;]{0,10}?"
            r"(价格最低|成本最低|响应最快|响应最慢|响应居中|"
            r"最便宜|更便宜|最快|更快|最慢|更慢|居中)"
        )
        relation_types = {
            "更快": "faster",
            "更慢": "slower",
            "更便宜": "cheaper",
            "最快": "fastest",
            "最慢": "slowest",
            "最便宜": "cheapest",
            "居中": "middle_latency",
            "价格最低": "cheapest",
            "成本最低": "cheapest",
            "响应最快": "fastest",
            "响应最慢": "slowest",
            "响应居中": "middle_latency",
        }
        for entity, relation in pattern.findall(user_request):
            rules.append(
                {
                    "type": "relation_claim",
                    "value": {"entity": entity, "relation": relation_types[relation]},
                }
            )
        return rules

    @classmethod
    def _comparison_derivations(
        cls, evidence: str
    ) -> list[tuple[str, str, str]]:
        option_values: dict[str, dict[str, str]] = {}
        metric_pattern = re.compile(
            r"(延迟|(?:每次)?成本|价格|耗时|速度|准确率|吞吐量)"
            r"[^\d负−-]*(负|[-−])?(\d+(?:\.\d+)?)"
        )
        for segment in re.split(r"[；;]", evidence):
            option = re.search(r"(?:方案)?([A-Z])(?=(?:延迟|成本|价格|耗时|速度|准确率|吞吐量))", segment)
            if option is None:
                continue
            metrics: dict[str, str] = {}
            for metric, sign, number in metric_pattern.findall(segment):
                normalized_metric = metric.removeprefix("每次")
                metrics[normalized_metric] = ("-" if sign else "") + number
            if metrics:
                option_values[option.group(1)] = metrics

        if len(option_values) != 2:
            return []
        left_name, right_name = sorted(option_values)
        left_metrics = option_values[left_name]
        right_metrics = option_values[right_name]
        derivations: list[tuple[str, str, str]] = []
        for metric in sorted(set(left_metrics) & set(right_metrics)):
            left_text = left_metrics[metric]
            right_text = right_metrics[metric]
            left = Decimal(left_text)
            right = Decimal(right_text)
            larger, smaller = (
                (left_text, right_text) if left >= right else (right_text, left_text)
            )
            difference = abs(left - right)
            if difference == 0:
                continue
            derivations.append(
                (metric, f"{larger} - {smaller}", cls._format_decimal(difference))
            )
        return derivations

    @staticmethod
    def _extract_sentence_limit(user_request: str) -> int | None:
        match = re.search(r"不超过\s*([一二两三四五六七八九十\d]+)\s*句话", user_request)
        if match is None:
            match = re.search(r"([一二两三四五六七八九十\d]+)\s*句话以内", user_request)
        if match:
            mapping = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}
            raw = match.group(1)
            return int(raw) if raw.isdigit() else mapping.get(raw)
        if "一句" in "".join(user_request.split()):
            return 1
        return None

    @staticmethod
    def _looks_like_record_query(user_request: str) -> bool:
        compact = "".join(user_request.split())
        has_aggregation = any(
            word in compact
            for word in (
                "总和", "合计", "统计", "数量", "平均",
                "最大", "最小", "最高", "最低", "最短",
            )
        )
        has_collection = any(
            marker in compact for marker in ("记录", "依次为", "分别为", "、")
        )
        return has_aggregation and has_collection

    def _compile_record_query(self, user_request: str) -> TaskProgram:
        prompt = f"""你是数据查询提取器。把用户文字中的每一条记录原样转换为结构化记录，并描述一次聚合查询。

用户任务：{user_request}

规则：
1. records 必须保留用户给出的全部记录，不得遗漏、修改或增加。
2. where 只放用户要求的筛选条件；没有筛选时使用空对象。
3. operation.op 只能是 count、sum、average、min、max。
4. count 的 field 使用空字符串；其他操作填写数值字段名。
5. answer_prefix 是结果数字前的简短中文，例如“A班平均分为”。
6. answer_suffix 是结果数字后的文字和句号，例如“分。”。
7. 只输出符合指定结构的 JSON。"""
        feedback = ""
        last_error = ""
        for _ in range(self.max_attempts):
            current_prompt = prompt + (f"\n上一次结果无效：{feedback}" if feedback else "")
            structured_generator = getattr(self.backend, "generate_structured", None)
            if callable(structured_generator):
                raw = structured_generator(current_prompt, self.RECORD_QUERY_SCHEMA)
            else:
                raw = self.backend.generate_prompt(current_prompt)
            try:
                plan = self._extract_json_object(raw)
                plan = self._normalize_record_plan(plan, user_request)
                self._validate_record_grounding(plan.get("records"), user_request)
                program = self._lower_record_query(plan, user_request)
                self._validate_policy(program, user_request)
                return program
            except (json.JSONDecodeError, ProgramError, CompilationFailed) as exc:
                last_error = str(exc)
                feedback = last_error
        raise CompilationFailed(
            f"记录查询编译在 {self.max_attempts} 次尝试后失败：{last_error}"
        )

    @classmethod
    def _normalize_record_plan(
        cls, plan: dict[str, Any], user_request: str
    ) -> dict[str, Any]:
        normalized = json.loads(json.dumps(plan, ensure_ascii=False))
        records = normalized.get("records")
        operation = normalized.get("operation")
        where = normalized.get("where")
        prefix = normalized.get("answer_prefix", "")
        if not isinstance(records, list) or not all(
            isinstance(item, dict) for item in records
        ) or not isinstance(operation, dict):
            return normalized

        op = operation.get("op")
        if op in {"sum", "average"} and records:
            packed_entries: list[tuple[str, str]] = []
            for record in records:
                if len(record) != 1:
                    packed_entries = []
                    break
                raw_value = next(iter(record.values()))
                if not isinstance(raw_value, str):
                    packed_entries = []
                    break
                match = re.fullmatch(
                    r"\s*(.+?)\s*(负|[-−])?(\d+(?:\.\d+)?)\s*", raw_value
                )
                if match is None:
                    packed_entries = []
                    break
                category, sign, number = match.groups()
                packed_entries.append(
                    (category.strip(), ("-" if sign else "") + number)
                )
            if packed_entries:
                categories = [category for category, _value in packed_entries]
                requested_field = operation.get("field")
                target = None
                if isinstance(requested_field, str) and requested_field in categories:
                    target = requested_field
                elif isinstance(prefix, str):
                    matches = [category for category in categories if category in prefix]
                    if matches:
                        target = max(matches, key=len)
                records = [
                    {"category": category, "value": value}
                    for category, value in packed_entries
                ]
                normalized["records"] = records
                if target is not None:
                    normalized["where"] = {"category": target}
                operation["field"] = "value"

        if op in {"sum", "average"} and records:
            dynamic_entries: list[tuple[Any, Any]] = []
            numeric_keys: list[str] = []
            for record in records:
                numeric_items: list[tuple[str, Any]] = []
                for key, value in record.items():
                    try:
                        Decimal(str(value))
                    except (InvalidOperation, ValueError):
                        continue
                    numeric_items.append((key, value))
                if len(numeric_items) != 1:
                    dynamic_entries = []
                    break
                numeric_key, numeric_value = numeric_items[0]
                numeric_keys.append(numeric_key)
                category = next(
                    (
                        value
                        for key, value in record.items()
                        if key != numeric_key
                        and isinstance(value, str)
                        and value
                        and value in user_request
                    ),
                    numeric_key,
                )
                dynamic_entries.append((category, numeric_value))

            if dynamic_entries and len(set(numeric_keys)) > 1:
                categories = [category for category, _value in dynamic_entries]
                requested_field = operation.get("field")
                target = None
                if isinstance(requested_field, str) and requested_field in categories:
                    target = requested_field
                elif isinstance(prefix, str):
                    matching_categories = [
                        category
                        for category in categories
                        if isinstance(category, str) and category in prefix
                    ]
                    if matching_categories:
                        target = max(matching_categories, key=len)
                records = [
                    {"category": category, "value": value}
                    for category, value in dynamic_entries
                ]
                normalized["records"] = records
                if target is not None:
                    normalized["where"] = {"category": target}
                operation["field"] = "value"

        if op in {"min", "max"} and isinstance(where, dict) and not where:
            source_values = cls._number_strings(user_request)
            record_values = cls._number_strings(json.dumps(records, ensure_ascii=False))
            if source_values and Counter(map(Decimal, source_values)) != Counter(
                map(Decimal, record_values)
            ):
                records = [{"value": value} for value in source_values]
                normalized["records"] = records
                operation["field"] = "value"

        if op == "count" and isinstance(prefix, str):
            candidates: list[tuple[int, str, Any]] = []
            for field_name in {key for record in records for key in record}:
                values = [record.get(field_name) for record in records]
                for value in values:
                    if isinstance(value, str) and value and value in prefix:
                        candidates.append((len(value), field_name, value))
            if candidates:
                _, field_name, value = max(candidates)
                normalized["where"] = {field_name: value}

        if op in {"sum", "average", "min", "max"}:
            field = operation.get("field")

            def is_numeric_field(field_name: str) -> bool:
                if not records or any(field_name not in record for record in records):
                    return False
                try:
                    for record in records:
                        Decimal(str(record[field_name]))
                except (InvalidOperation, ValueError):
                    return False
                return True

            if not isinstance(field, str) or not is_numeric_field(field):
                excluded = set(normalized.get("where", {}))
                numeric_fields = sorted(
                    field_name
                    for field_name in {key for record in records for key in record}
                    if field_name not in excluded and is_numeric_field(field_name)
                )
                if len(numeric_fields) == 1:
                    operation["field"] = numeric_fields[0]
        return normalized

    @staticmethod
    def _number_strings(text: str) -> list[str]:
        normalized = text.replace("−", "-").replace("负", "-")
        return re.findall(r"(?<![\d.])-?\d+(?:\.\d+)?", normalized)

    @staticmethod
    def _validate_record_grounding(records: Any, user_request: str) -> None:
        if not isinstance(records, list):
            raise CompilationFailed("records 必须是列表")

        def numbers(text: str) -> Counter[Decimal]:
            values: Counter[Decimal] = Counter()
            for match in SemanticCompiler._number_strings(text):
                try:
                    values[Decimal(match)] += 1
                except InvalidOperation:
                    continue
            return values

        source_numbers = numbers(user_request)
        record_numbers = numbers(json.dumps(records, ensure_ascii=False))
        if source_numbers != record_numbers:
            missing = source_numbers - record_numbers
            added = record_numbers - source_numbers
            details: list[str] = []
            if missing:
                details.append(
                    "遗漏 " + ", ".join(f"{value}×{count}" for value, count in missing.items())
                )
            if added:
                details.append(
                    "新增 " + ", ".join(f"{value}×{count}" for value, count in added.items())
                )
            raise CompilationFailed("提取记录中的数字与用户原文不一致：" + "；".join(details))

    @staticmethod
    def _lower_record_query(plan: dict[str, Any], user_request: str) -> TaskProgram:
        records = plan.get("records")
        where = plan.get("where")
        operation = plan.get("operation")
        prefix = plan.get("answer_prefix")
        suffix = plan.get("answer_suffix")
        if not isinstance(records, list) or not records or not all(
            isinstance(item, dict) for item in records
        ):
            raise CompilationFailed("records 必须是非空的对象列表")
        if not isinstance(where, dict):
            raise CompilationFailed("where 必须是对象")
        if not isinstance(operation, dict) or operation.get("op") not in {
            "count", "sum", "average", "min", "max"
        }:
            raise CompilationFailed("operation.op 不受支持")
        op = operation["op"]
        field = operation.get("field")
        if op != "count" and (not isinstance(field, str) or not field):
            raise CompilationFailed(f"{op} 操作必须提供数值字段")
        if not isinstance(prefix, str) or not prefix.strip():
            raise CompilationFailed("answer_prefix 不能为空")
        if not isinstance(suffix, str):
            raise CompilationFailed("answer_suffix 必须是字符串")

        aggregate_input: dict[str, Any] = {
            "records": records,
            "where": where,
            "operation": {"op": op},
        }
        if op != "count":
            aggregate_input["operation"]["field"] = field

        final_acceptance: list[dict[str, Any]] = [
            {"type": "non_empty"},
            {"type": "numbers_grounded"},
        ]
        compact = "".join(user_request.split())
        if "一句" in compact or "1句" in compact:
            final_acceptance.append({"type": "max_sentences", "value": 1})
        return TaskProgram.from_dict(
            {
                "version": "0.1",
                "goal": user_request.strip(),
                "final_step": "explain",
                "steps": [
                    {
                        "id": "aggregate",
                        "capability": "tool.records",
                        "instruction": "对已提取并筛选的记录执行确定性聚合",
                        "input": aggregate_input,
                        "acceptance": [{"type": "non_empty"}],
                    },
                    {
                        "id": "explain",
                        "capability": "tool.template",
                        "instruction": "把已验证的聚合结果填入答案",
                        "input": {"template": prefix.strip() + "{aggregate}" + suffix},
                        "depends_on": ["aggregate"],
                        "max_attempts": 1,
                        "acceptance": final_acceptance,
                    },
                ],
            }
        )

    def _compile_deterministic(self, user_request: str) -> TaskProgram | None:
        compact = "".join(user_request.split())
        has_math_intent = any(
            marker in compact
            for marker in (
                "计算", "等于多少", "结果是多少", "乘以", "加上", "减去", "除以",
                "×", "÷", "*",
            )
        )
        if not has_math_intent:
            return None
        match = re.search(
            r"(-?\d+(?:\.\d+)?)"
            r"(乘以|乘|×|[xX*]|加上|加|\+|减去|减|-|除以|除|÷|/)"
            r"(-?\d+(?:\.\d+)?)",
            compact,
        )
        if match is None:
            return None

        left_text, operator_text, right_text = match.groups()
        operators = {
            "乘以": ("*", lambda left, right: left * right),
            "乘": ("*", lambda left, right: left * right),
            "×": ("*", lambda left, right: left * right),
            "x": ("*", lambda left, right: left * right),
            "X": ("*", lambda left, right: left * right),
            "*": ("*", lambda left, right: left * right),
            "加上": ("+", lambda left, right: left + right),
            "加": ("+", lambda left, right: left + right),
            "+": ("+", lambda left, right: left + right),
            "减去": ("-", lambda left, right: left - right),
            "减": ("-", lambda left, right: left - right),
            "-": ("-", lambda left, right: left - right),
            "除以": ("/", lambda left, right: left / right),
            "除": ("/", lambda left, right: left / right),
            "÷": ("/", lambda left, right: left / right),
            "/": ("/", lambda left, right: left / right),
        }
        symbol, operation = operators[operator_text]
        try:
            result = operation(Decimal(left_text), Decimal(right_text))
        except (DivisionByZero, InvalidOperation):
            return None

        expected = self._format_decimal(result)
        expression = f"{left_text} {symbol} {right_text}"
        wants_explanation = any(
            word in compact for word in ("说明", "解释", "一句", "中文", "回答", "告诉")
        )
        steps: list[dict[str, Any]] = [
            {
                "id": "calculate",
                "capability": "tool.math",
                "instruction": f"计算 {left_text} {operator_text} {right_text}",
                "input": {"expression": expression},
                "acceptance": [{"type": "equals", "value": expected}],
            }
        ]
        final_step = "calculate"

        if wants_explanation:
            acceptance: list[dict[str, Any]] = [
                {"type": "non_empty"},
                {"type": "contains_all", "value": [left_text, right_text, expected]},
                {"type": "numbers_grounded"},
            ]
            if "一句" in compact or "1句" in compact:
                acceptance.append({"type": "max_sentences", "value": 1})
            steps.append(
                {
                    "id": "explain",
                    "capability": "model.text",
                    "instruction": (
                        f"根据已验证的计算证据，直接说明 {left_text} {operator_text} "
                        f"{right_text} 的结果，不要添加无关内容。"
                    ),
                    "depends_on": ["calculate"],
                    "max_attempts": 2,
                    "acceptance": acceptance,
                }
            )
            final_step = "explain"

        program = TaskProgram.from_dict(
            {
                "version": "0.1",
                "goal": user_request.strip(),
                "final_step": final_step,
                "steps": steps,
            }
        )
        self._validate_policy(program, user_request)
        return program

    def _compile_deterministic_records(
        self, user_request: str
    ) -> TaskProgram | None:
        collection = re.search(
            r"(?:记录为|依次为|分别为)\s*[：:]?\s*(.+?)(?:。|$)",
            user_request,
        )
        if collection is None:
            return None
        pieces = [
            piece.strip()
            for piece in re.split(r"[、，,]", collection.group(1))
            if piece.strip()
        ]
        if len(pieces) < 2:
            return None

        query_text = user_request[collection.end():]
        if all(not self._number_strings(piece) for piece in pieces) and any(
            word in query_text for word in ("统计", "数量", "多少", "几个")
        ):
            distinct_values = list(dict.fromkeys(pieces))
            matching_values = [value for value in distinct_values if value in query_text]
            if not matching_values:
                return None
            target = max(matching_values, key=len)
            plan = {
                "records": [{"category": value} for value in pieces],
                "where": {"category": target},
                "operation": {"op": "count", "field": ""},
                "answer_prefix": f"{target}数量为",
                "answer_suffix": "。",
            }
            program = self._lower_record_query(plan, user_request)
            self._validate_policy(program, user_request)
            return program

        parsed: list[tuple[str, str]] = []
        for piece in pieces:
            match = re.fullmatch(r"(.*?)(负|[-−])?(\d+(?:\.\d+)?)", piece)
            if match is None:
                return None
            label, sign, number = match.groups()
            parsed.append((label.strip(), ("-" if sign else "") + number))

        labels = [label for label, _number in parsed]
        if any(labels) and not all(labels):
            return None
        if "总和" in user_request or "合计" in user_request:
            op, result_word = "sum", "总和"
        elif "平均" in user_request:
            op, result_word = "average", "平均值"
        elif "最大" in user_request:
            op, result_word = "max", "最大值"
        elif "最高" in user_request:
            op, result_word = "max", "最高值"
        elif "最短" in user_request:
            op, result_word = "min", "最短值"
        elif "最低" in user_request:
            op, result_word = "min", "最低值"
        elif "最小" in user_request:
            op, result_word = "min", "最小值"
        else:
            return None

        distinct_labels = list(dict.fromkeys(label for label in labels if label))
        matching_labels = [label for label in distinct_labels if label in query_text]
        target = max(matching_labels, key=len) if matching_labels else None
        records = [
            ({"category": label, "value": number} if label else {"value": number})
            for label, number in parsed
        ]
        plan = {
            "records": records,
            "where": {"category": target} if target is not None else {},
            "operation": {"op": op, "field": "value"},
            "answer_prefix": f"{target or ''}{result_word}为",
            "answer_suffix": "。",
        }
        self._validate_record_grounding(records, user_request)
        program = self._lower_record_query(plan, user_request)
        self._validate_policy(program, user_request)
        return program

    @staticmethod
    def _format_decimal(value: Decimal) -> str:
        rendered = format(value.normalize(), "f")
        return "0" if rendered in ("-0", "") else rendered

    def _validate_policy(self, program: TaskProgram, user_request: str) -> None:
        if len(program.steps) > self.max_steps:
            raise CompilationFailed(
                f"任务包含 {len(program.steps)} 个步骤，超过上限 {self.max_steps}"
            )
        allowed = set(self.allowed_capabilities)
        steps_by_id = {step.id: step for step in program.steps}
        for step in program.steps:
            capabilities = (step.capability, *step.fallback_capabilities)
            unlisted = [capability for capability in capabilities if capability not in allowed]
            if unlisted:
                raise CompilationFailed(f"能力 {unlisted[0]!r} 不在允许列表中")
            if step.fallback_capabilities and step.capability_contract is None:
                raise CompilationFailed(
                    f"带替代能力的步骤 {step.id!r} 必须声明 capability_contract"
                )
            if step.capability_contract is not None:
                expected = step.capability_contract.fingerprint
                for capability in capabilities:
                    actual = BUILTIN_CONTRACTS[capability].fingerprint
                    if actual != expected:
                        raise CompilationFailed(
                            f"能力 {capability!r} 的契约指纹与步骤 {step.id!r} 不匹配"
                        )
            if step.capability_manifest is not None:
                expected_manifest = step.capability_manifest.digest
                for capability in capabilities:
                    actual_manifest = BUILTIN_MANIFESTS[capability].digest
                    if actual_manifest != expected_manifest:
                        raise CompilationFailed(
                            f"能力 {capability!r} 的 manifest 与步骤 {step.id!r} 不匹配"
                        )
            for capability in capabilities:
                self._validate_capability_contract(step, capability, steps_by_id)

        self._validate_final_step(program)
        self._validate_user_constraints(program, user_request)

    @staticmethod
    def _validate_capability_contract(
        step: Any, capability: str, steps_by_id: dict[str, Any]
    ) -> None:
        if capability == "model.text" and not step.acceptance:
            raise CompilationFailed(f"模型步骤 {step.id!r} 缺少验收规则")
        if capability == "tool.math":
            expression = step.input.get("expression")
            if not isinstance(expression, str) or not expression.strip():
                raise CompilationFailed(
                    f"计算步骤 {step.id!r} 必须在 input.expression 中提供算式"
                )
        if capability == "tool.relations":
            if (step.input.get("source") not in step.depends_on
                    or not isinstance(step.input.get("claims"), list)
                    or not step.input["claims"]):
                raise CompilationFailed("关系检查必须引用已有依赖并提供非空 claims")
        if capability == "tool.comparison_text":
            if (step.input.get("source") not in step.depends_on
                    or step.input.get("guard") not in step.depends_on
                    or not isinstance(step.input.get("claims"), list)
                    or not step.input["claims"]):
                raise CompilationFailed("比较文本能力必须引用证据、关系检查和 claims")
            if step.input.get("guard") not in step.control_dependencies:
                raise CompilationFailed("比较文本能力的关系检查必须声明为控制依赖")
            source = steps_by_id[step.input["source"]]
            guard = steps_by_id[step.input["guard"]]
            if (source.capability != "tool.literal"
                    or guard.capability != "tool.relations"
                    or guard.input.get("source") != source.id
                    or guard.input.get("claims") != step.input.get("claims")):
                raise CompilationFailed("比较文本能力的证据或关系检查来源不可信")
        if capability == "tool.template":
            template = step.input.get("template")
            if not isinstance(template, str) or not template:
                raise CompilationFailed(
                    f"模板步骤 {step.id!r} 必须在 input.template 中提供模板"
                )
        if capability == "tool.records":
            if not isinstance(step.input.get("records"), list):
                raise CompilationFailed(
                    f"数据步骤 {step.id!r} 必须在 input.records 中提供记录列表"
                )
            operation = step.input.get("operation")
            if not isinstance(operation, dict) or operation.get("op") not in {
                "count", "sum", "average", "min", "max"
            }:
                raise CompilationFailed(
                    f"数据步骤 {step.id!r} 必须提供受支持的 input.operation"
                )
        if capability == "tool.literal" and "value" not in step.input:
            raise CompilationFailed(
                f"证据步骤 {step.id!r} 必须在 input.value 中提供内容"
            )

    @staticmethod
    def _validate_final_step(program: TaskProgram) -> None:
        by_id = {step.id: step for step in program.steps}
        required: set[str] = set()
        pending = [program.final_step]
        while pending:
            step_id = pending.pop()
            if step_id in required:
                continue
            required.add(step_id)
            pending.extend(by_id[step_id].depends_on)

        unused = sorted(set(by_id) - required)
        if unused:
            raise CompilationFailed(
                "final_step 必须是用户最终结果，当前存在无法通向 final_step 的步骤："
                + ", ".join(unused)
            )

    @staticmethod
    def _validate_user_constraints(program: TaskProgram, user_request: str) -> None:
        compact_request = "".join(user_request.split())
        if "一句" in compact_request or "1句" in compact_request:
            final = next(step for step in program.steps if step.id == program.final_step)
            has_sentence_limit = any(
                rule.type == "max_sentences" and rule.value == 1
                for rule in final.acceptance
            )
            if not has_sentence_limit:
                raise CompilationFailed(
                    "用户要求只用一句话，但最终步骤缺少 max_sentences=1 验收规则"
                )

    @staticmethod
    def _extract_json_object(raw: str) -> dict[str, Any]:
        decoder = json.JSONDecoder()
        for index, character in enumerate(raw):
            if character != "{":
                continue
            try:
                value, _ = decoder.raw_decode(raw[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
        raise json.JSONDecodeError("没有找到 JSON 对象", raw, 0)

    def _prompt(self, user_request: str, feedback: str) -> str:
        capabilities = ", ".join(self.allowed_capabilities)
        return f"""你是 VDNC VM 的语义编译器。把用户任务编译成一个严格 JSON 对象。

用户任务：{user_request}

只允许使用这些能力：{capabilities}

输出结构：
{{
  "version": "0.1",
  "goal": "用户的完整目标",
  "final_step": "最终步骤 id",
  "steps": [
    {{
      "id": "简短英文标识",
      "capability": "允许的能力名称",
      "fallback_capabilities": [],
      "capability_contract": null,
      "capability_manifest": null,
      "instruction": "这一小步的明确要求",
      "input": {{}},
      "depends_on": [],
      "control_dependencies": [],
      "max_attempts": 2,
      "acceptance": [{{"type": "non_empty"}}]
    }}
  ]
}}

支持的验收规则：
- {{"type":"non_empty"}}
- {{"type":"contains","value":"文字"}}
- {{"type":"contains_all","value":["文字1","文字2"]}}
- {{"type":"contains_none","value":["禁止文字1","禁止文字2"]}}
- {{"type":"contains_ordered","value":["先出现","后出现"]}}
- {{"type":"same_clause_ordered","value":["同一分句先出现","后出现"]}}
- {{"type":"relation_claim","value":{{"entity":"A","relation":"cheapest"}}}}
- {{"type":"equals","value":"精确结果"}}
- {{"type":"json"}}
- {{"type":"max_sentences","value":正整数}}
- {{"type":"max_chars","value":正整数}}
- {{"type":"numbers_grounded"}}
- {{"type":"relations_valid"}}
- {{"type":"entity_metrics_grounded","value":{{"source":"证据步骤id","require_all":true}}}}
- {{"type":"relations_grounded","value":{{"source":"证据步骤id","claims":[{{"entity":"A","relation":"fastest"}}]}}}}

能力输入契约：
- tool.math: {{"expression":"25 * 4"}}
- tool.template: {{"template":"结果为{{前序步骤id}}。"}}
- tool.records: {{
    "records":[{{"分类":"A","数值":10}}, {{"分类":"B","数值":20}}],
    "where":{{"分类":"A"}},
    "operation":{{"op":"sum","field":"数值"}}
  }}
- tool.records 的 op 只能是 count、sum、average、min、max；count 不需要 field。
- tool.literal: {{"value":"需要作为已验证证据传递的原文"}}
- tool.relations: {{"source":"证据步骤id","claims":[{{"entity":"A","relation":"fastest"}}]}}
- tool.comparison_text: {{"source":"证据步骤id","guard":"关系检查步骤id","claims":[{{"entity":"A","relation":"fastest"}}],"include_all_metrics":true}}

编译规则：
1. 能用 tool.math 完成的计算不要交给模型猜测，expression 必须是只含数字与算术符号的字符串。
2. 每个 model.text 步骤必须有可执行的验收规则。
3. 验收规则必须与 instruction 完全一致，不能出现句数等契约冲突。
4. tool.math 必须设置 input.expression，例如 {{"expression":"25 * 4"}}。
5. 数据筛选、计数或聚合必须使用 tool.records，并把用户提供的每条记录完整写入 records。
6. final_step 必须指向呈现给用户的最终步骤，所有其他步骤必须能通过依赖关系通向它。
7. 用户要求一句话时，最终步骤必须包含 {{"type":"max_sentences","value":1}}。
8. 后续步骤通过 depends_on 声明全部执行依赖，不要在 input 中伪造结果。
9. 只负责允许或阻止后续执行、且输出不应作为内容的依赖，同时列入 control_dependencies；它必须是 depends_on 的子集。其他依赖输出会提供给能力和验收规则。
10. fallback_capabilities 只能列出与主能力使用相同 input、instruction 和 acceptance 契约、且 capability_contract 指纹完全一致的可替代能力；manifest 由编译器在解析后绑定，模型不要自行构造；没有经过确认的兼容能力时保持空列表并把 capability_contract 与 capability_manifest 设为 null。
11. 步骤越少越好，最多 {self.max_steps} 步。
12. 不得调用网络、文件、Shell 或未声明能力。
13. 只输出 JSON，不要使用 Markdown 代码块，不要解释。

{feedback}"""
