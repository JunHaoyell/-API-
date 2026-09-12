# 实验 020：结果驱动的能力回退路由

## 研究问题

实验 019 已能区分完成、普通验证失败、证据与契约矛盾、语义不支持、能力错误和意外执行错误。本实验进一步研究：这些状态能否稳定决定 `retry`、`fallback`、`complete` 或 `stop`，以及替代能力能否在不修改原步骤契约的情况下完成任务。

核心安全条件是：回退只能替换执行能力，不能重写 `input`、`instruction`、依赖或 `acceptance`。尤其是 `contract_conflict`，任何替代能力都不能绕过已经证明的事实矛盾。

## 冻结路由策略

`benchmarks/outcome-routing-policy.json` 冻结了 13 种状态、剩余尝试和替代能力组合。语料 SHA-256 为 `3519cd6bd3cd4edaebe01c9d97f132b119d38b5308c52a7ec1c305d695252f30`。

| 状态 | 有剩余尝试 | 有替代能力 | 动作 |
| --- | --- | --- | --- |
| `verified` | 任意 | 任意 | `complete` |
| `verification_failed` | 是 | 任意 | `retry` |
| `verification_failed` | 否 | 是 | `fallback` |
| `verification_failed` | 否 | 否 | `stop` |
| `unsupported` | 任意 | 是 | `fallback` |
| `capability_error` | 任意 | 是 | `fallback` |
| `contract_conflict` | 任意 | 任意 | `stop` |
| `execution_error` 或未知状态 | 任意 | 任意 | `stop` |

基线策略只区分成功与失败：成功完成，有预算就重试，否则停止。它无法识别立即切换和禁止重试的状态。

| 策略 | 错误动作 | 模型调用 |
| --- | ---: | ---: |
| 通用重试策略 | 7/13 | 0 |
| 结果驱动策略 | 0/13 | 0 |

详细结果为 `outcome-routing-generic.json` 和 `outcome-routing-aware.json`。这个冻结集验证策略与实现是否一致，不代表生产状态分布或路由收益。

## 字节码与运行时

步骤增加可选的有序替代能力列表：

```json
{
  "id": "respond",
  "capability": "tool.not_installed",
  "fallback_capabilities": ["model.text"],
  "instruction": "只输出能力切换成功",
  "max_attempts": 2,
  "acceptance": [{"type": "equals", "value": "能力切换成功"}]
}
```

列表最多包含三个非空且不重复的能力名称，也不能重复主能力。`max_attempts` 是每个能力的候选预算，因此当前静态上限为四个能力乘十次候选。没有声明替代能力的旧程序保持原行为。

运行时按声明顺序选择能力。创建实际调用步骤时只替换 `capability` 字段，原 `input`、`instruction`、依赖和 `acceptance` 对象保持不变。替代能力仍必须通过同一验证器；回退产生内容并不等于完成任务。

语义编译器会对主能力和每个替代能力执行相同的允许列表与内置输入契约检查。例如，不能把 `tool.shell` 藏在替代列表里，也不能声明缺少 `expression` 的 `tool.math` 回退。编译提示默认使用空列表，只允许声明共享同一接口的已知替代能力。

每个候选记录实际 `capability`。步骤报告额外保存 `selected_capability` 和路由事件；事件包含当前能力、结果、动作、下一能力和原因。下游证据同时记录实际能力与 `declared_capability`，避免回退后来源被误报为主能力。benchmark 新增 `route_trace` 和 `capability_switches`，并继续单独统计模式级的 `fallbacks`。

## 确定性回退实验

`benchmarks/capability-fallback.json` 覆盖三个执行案例：能力未安装后切换到 literal；原能力两次验证失败后切换到 template；关系契约矛盾时虽然声明替代能力仍必须停止。

| 案例 | 结果 | 原能力重试 | 能力切换 | 模型调用 |
| --- | --- | ---: | ---: | ---: |
| 能力缺失后回退 | `completed` | 0 | 1 | 0 |
| 验证预算耗尽后回退 | `completed` | 1 | 1 | 0 |
| 契约矛盾 | `contract_conflict` | 0 | 0 | 0 |

详细报告为 `capability-fallback-results.json`。前两题都由替代能力通过原验收规则；第三题的路由追踪明确为 `contract_conflict → stop`，声明的 `tool.literal` 没有执行。

## 本地模型回退

`benchmarks/neural-capability-fallback.json` 把缺失的确定性能力回退到 `model.text`，要求 gemma3:4b 严格输出“能力切换成功”。在温度 0.2、seed 11、23、37 下：

| 通过率 | 模型调用 | 输入 Token | 输出 Token | 重试 | 能力切换 | 平均耗时 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3/3 | 3 | 261 | 15 | 0 | 3 | 0.95 秒 |

三轮都只调用模型一次并通过原 `equals` 契约。运行跳过预热，因此 seed 11 包含 2.46 秒的首次加载开销，seed 23 和 37 分别约为 0.18 与 0.19 秒。详细结果为 `neural-capability-fallback-results.json`。这只验证执行和追踪链路，不足以推断复杂任务上的模型回退质量。

## 回归与测试

- 113 项单元测试通过。
- schema 测试拒绝字符串、空名称、重复主能力、重复替代能力和超过三个替代能力。
- 运行时测试覆盖能力错误、语义不支持、普通验证耗尽、契约矛盾、验收不可绕过和下游来源追踪。
- benchmark 测试确认重试与能力切换分开计数，并保存候选能力及路由事件。
- 原关系排列集在 seed 11、23、37 下仍为 18/18，全部零模型调用，报告为 `relation-permutations-outcome-routing.json`。
- 原安全拒绝集仍分别得到 `contract_conflict` 和 `unsupported`，没有重试、能力切换或模型调用，报告为 `relation-safe-rejection-outcomes-v2.json`。

## 限制与下一步

`fallback_capabilities` 当前只声明名称。编译器能检查已知内置能力的输入结构，却不能证明两个自定义能力实现同一语义契约；手写字节码也不会经过语义编译器的允许列表策略。一个不可信能力仍可能谎报结构化的 `supported`，因此能力注册中心和验证能力属于当前可信计算基。

回退顺序也是静态的，没有利用模型内存、冷启动时间、设备负载、历史通过率或剩余 Token 预算。每个替代能力获得完整 `max_attempts`，虽有静态上限，但还没有任务级总成本预算。`execution_error` 会保守停止，不会根据瞬时故障类型切换。

下一步应给能力包增加可比较的输入契约、输出契约、验证器身份和版本指纹，只有兼容指纹匹配时才允许进入替代列表。随后再研究预算感知选择：在兼容能力集合中，根据冷启动、内存、延迟和历史验证通过率选择下一能力，并把总调用数与资源消耗限制在任务级预算内。

## 复现

```bash
python3 -m experiments.outcome_routing_audit --mode generic --output outcome-routing-generic.json
python3 -m experiments.outcome_routing_audit --mode outcome-aware --output outcome-routing-aware.json
python3 -m vdnc_vm benchmark benchmarks/capability-fallback.json --models gemma3:4b --modes vdnc --seeds 11 --skip-warmup --output capability-fallback-results.json
python3 -m vdnc_vm benchmark benchmarks/neural-capability-fallback.json --models gemma3:4b --modes vdnc --temperature 0.2 --seeds 11 23 37 --skip-warmup --output neural-capability-fallback-results.json
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-relation-permutations.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 23 37 --compiler-attempts 1 --timeout-seconds 30 --skip-warmup --output relation-permutations-outcome-routing.json
python3 -m unittest discover -s tests
```

除本地模型回退命令外，其余命令不连接 Ollama。所有实验都不使用云端 API。
