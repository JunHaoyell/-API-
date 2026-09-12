from __future__ import annotations

import json
from dataclasses import dataclass
from dataclasses import field
from time import perf_counter
from typing import Any, Protocol
from urllib import error, request

from .schema import StepSpec


class ModelBackend(Protocol):
    def generate(self, step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
        """Generate or repair a result for one task step."""


@dataclass(frozen=True)
class ModelCallMetrics:
    wall_seconds: float
    total_seconds: float | None
    load_seconds: float | None
    prompt_tokens: int | None
    output_tokens: int | None


@dataclass
class DemoBackend:
    """Deterministic backend used to exercise the VM without a downloaded model."""

    def generate(self, step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
        dependency_text = " ".join(
            str(evidence.get("output", evidence))
            if isinstance(evidence, dict)
            else str(evidence)
            for evidence in context.values()
        )
        if feedback:
            return f"{step.instruction} 已根据验证反馈修复。已知结果：{dependency_text}".strip()
        return f"{step.instruction} 已知结果：{dependency_text}".strip()


@dataclass
class OllamaBackend:
    model: str
    base_url: str = "http://127.0.0.1:11434"
    timeout_seconds: int = 120
    think: bool | str = False
    temperature: float = 0.0
    seed: int = 42
    metrics: list[ModelCallMetrics] = field(default_factory=list, init=False)

    def generate(self, step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
        prompt = self._build_prompt(step, context, feedback)
        return self.generate_prompt(prompt)

    def generate_prompt(self, prompt: str) -> str:
        return self._generate_prompt(prompt)

    def generate_structured(self, prompt: str, schema: dict[str, Any]) -> str:
        return self._generate_prompt(prompt, output_format=schema)

    def _generate_prompt(
        self, prompt: str, output_format: dict[str, Any] | str | None = None
    ) -> str:
        request_body: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "think": self.think,
            "options": {
                "temperature": self.temperature,
                "seed": self.seed,
            },
        }
        if output_format is not None:
            request_body["format"] = output_format
        payload = json.dumps(
            request_body,
            ensure_ascii=False,
        ).encode("utf-8")
        http_request = request.Request(
            f"{self.base_url.rstrip('/')}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = perf_counter()
        try:
            with request.urlopen(http_request, timeout=self.timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            detail = self._http_error_detail(exc)
            if exc.code == 404:
                raise RuntimeError(
                    f"Ollama 找不到模型 {self.model!r}。"
                    f"请先运行：ollama pull {self.model}。服务返回：{detail}"
                ) from exc
            raise RuntimeError(f"Ollama 返回 HTTP {exc.code}：{detail}") from exc
        except (error.URLError, TimeoutError) as exc:
            raise RuntimeError(
                f"无法连接本地 Ollama 服务 {self.base_url}。"
                "请先启动 Ollama 应用或运行 ollama serve。"
            ) from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError("Ollama 返回了无法解析的响应") from exc

        result = body.get("response")
        if not isinstance(result, str):
            raise RuntimeError("local model returned an invalid response")
        self.metrics.append(
            ModelCallMetrics(
                wall_seconds=perf_counter() - started,
                total_seconds=self._nanoseconds_to_seconds(body.get("total_duration")),
                load_seconds=self._nanoseconds_to_seconds(body.get("load_duration")),
                prompt_tokens=self._optional_int(body.get("prompt_eval_count")),
                output_tokens=self._optional_int(body.get("eval_count")),
            )
        )
        return result.strip()

    def reset_metrics(self) -> None:
        self.metrics.clear()

    @staticmethod
    def _nanoseconds_to_seconds(value: Any) -> float | None:
        return value / 1_000_000_000 if isinstance(value, int) else None

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        return value if isinstance(value, int) else None

    @staticmethod
    def _http_error_detail(exc: error.HTTPError) -> str:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            body = json.loads(raw)
            if isinstance(body, dict) and isinstance(body.get("error"), str):
                return body["error"]
            return raw.strip() or exc.reason
        except (OSError, json.JSONDecodeError):
            return str(exc.reason)

    @staticmethod
    def _build_prompt(step: StepSpec, context: dict[str, Any], feedback: list[str]) -> str:
        acceptance = [
            {"type": rule.type, "value": rule.value}
            for rule in step.acceptance
        ]
        evidence = {
            name: item.get("output", item) if isinstance(item, dict) else item
            for name, item in context.items()
        }
        lines = [
            "只完成当前要求并直接返回结果。",
            f"要求：{step.instruction}",
        ]
        if step.input:
            lines.append(f"输入：{json.dumps(step.input, ensure_ascii=False)}")
        if evidence:
            lines.append(f"已验证证据：{json.dumps(evidence, ensure_ascii=False)}")
        relation_requirements = [
            "".join(str(item) for item in rule.value)
            for rule in step.acceptance
            if rule.type == "same_clause_ordered"
            and isinstance(rule.value, list)
            and rule.value
        ]
        relation_labels = {
            "faster": "更快",
            "slower": "更慢",
            "fastest": "最快",
            "slowest": "最慢",
            "cheaper": "更便宜",
            "cheapest": "最便宜",
            "middle_latency": "延迟居中",
        }
        relation_requirements.extend(
            str(rule.value.get("entity")) + relation_labels[str(rule.value.get("relation"))]
            for rule in step.acceptance
            if rule.type == "relation_claim"
            and isinstance(rule.value, dict)
            and rule.value.get("entity")
            and str(rule.value.get("relation")) in relation_labels
        )
        if relation_requirements:
            lines.append(
                "必须分别明确表达这些关系，不可只写其反向关系："
                + "；".join(relation_requirements)
            )
        required_terms = [
            str(item)
            for rule in step.acceptance
            if rule.type == "contains_all" and isinstance(rule.value, list)
            for item in rule.value
        ]
        if required_terms:
            lines.append("输出前逐项核对，以下内容一个都不能遗漏：" + "；".join(required_terms))
        if acceptance:
            lines.append(f"验收约束：{json.dumps(acceptance, ensure_ascii=False)}")
        if feedback:
            lines.append(f"需要修正：{json.dumps(feedback, ensure_ascii=False)}")
        if relation_requirements:
            lines.append(
                "成稿格式：把以下每个关系短语原样写入正文，短语后用括号列出该实体的全部证据数值"
                "（包括响应时间和价格等不同指标，不得只保留与结论相关的指标）："
                + "；".join(relation_requirements)
                + "。各项用分号连接，不添加额外解释，并遵守其余验收约束。"
                "证据中的指标名称和计量范围也要保留，例如“每次”不能省略。"
                "只返回完整成稿。"
            )
        return "\n".join(lines)
