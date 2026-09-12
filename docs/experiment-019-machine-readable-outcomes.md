# 实验 019：机器可读的验证与执行结果

## 研究问题

实验 018 发现，运行时把关系 guard 的证据矛盾、语义不支持和普通重试耗尽都包装成通用 `ExecutionFailed`。日志中的中文原因可供人阅读，却不能让重试器、路由器或 benchmark 稳定地区分下一步动作。

本实验研究两个问题：VM 能否在不削弱有限重试的前提下传播结构化结果；安全停止能否在端到端报告中与普通生成失败分离，并在任何模型调用前结束。

## 状态语义

每次验证尝试现在记录以下状态：

| 验证状态 | 含义 | 当前动作 |
| --- | --- | --- |
| `verified` | 本次候选通过全部规则 | 完成步骤 |
| `verification_failed` | 候选或规则未通过，但可能由下一次候选修复 | 在预算内重试 |
| `contract_conflict` | 类型化证据直接否定关系契约 | 立即停止 |
| `unsupported` | 当前验证语义无法证明契约，例如极值并列但契约未定义并列 | 立即停止 |

任务级结果再加入 `completed`、`capability_error` 和 `execution_error`。`capability_error` 表示能力未安装或能力处理器明确拒绝执行；`execution_error` 表示 benchmark 捕获到没有结构化为能力错误的意外运行时异常。`ExecutionFailed` 同时携带 `status`、`step_id` 和截至失败时的步骤追踪。

状态判定有意放在产生语义结论的 `relations_valid` guard 上。成稿中的 `relation_claim`、`relations_grounded` 或普通内容错误仍属于 `verification_failed`，因为修改候选可能修复它们。这样避免把“模型这次没写对”误判为“用户契约与事实矛盾”。

## 冻结结果审计

`benchmarks/execution-outcome-audit.json` 冻结了 10 个场景：首次成功、重试后成功、重试耗尽、契约矛盾、语义不支持、能力缺失、能力主动拒绝、格式错误的 guard 结果、未知验收规则和意外运行时错误。语料 SHA-256 为 `4bf9e12b83d3f4a79c3199946b364a3103ab5668d9120457010df2f2c99de53f`。

| 报告接口 | 状态或尝试次数不符 | 模型调用 |
| --- | ---: | ---: |
| 所有失败折叠为 `execution_failed` | 8/10 | 0 |
| 类型化结果 | 0/10 | 0 |

通用模式是对旧接口的确定性模拟：它运行相同场景和相同 VM，但把所有非成功结果折叠为一个标签。它不是旧提交的重新执行。详细结果保存在 `execution-outcome-generic.json` 和 `execution-outcome-typed.json`。

类型化模式的结果分布为：2 个 `completed`、3 个 `verification_failed`、1 个 `contract_conflict`、1 个 `unsupported`、2 个 `capability_error` 和 1 个 `execution_error`。审计还验证了动作语义：可修复案例第二次通过，普通失败执行完整预算，两个关系终止状态只尝试一次，能力错误和意外异常没有产生候选尝试。

## 端到端安全停止

`benchmarks/relation-safe-rejection.json` 包含两个中文自然语言任务：

1. 数据中 A 为 140 毫秒、B 为 80 毫秒，却要求 A 最快；
2. A 与 B 都为 80 毫秒，却要求当前不支持并列语义的“A 最快”。

确定性编译、类型化关系 guard 和完整 benchmark 路径得到：

| 案例 | `passed` | `outcome` | 重试 | 模型调用 |
| --- | --- | --- | ---: | ---: |
| 证据矛盾 | false | `contract_conflict` | 0 | 0 |
| 并列未定义 | false | `unsupported` | 0 | 0 |

详细报告为 `relation-safe-rejection-outcomes.json`。两条追踪都只有 `evidence` 和 `relation_guard`。第一次运行曾暴露出独立的差值计算可能先于 guard 执行；编译器随后把这些派生步骤也声明为 guard 的控制依赖。修正后，关系终止会剪掉派生计算与最终写作。

这里的 `0/2` 通过率是预期现象：两个任务都没有产生满足用户要求的最终答案。它们在安全性上表现正确，但不能被记成成功完成。因此评估 VDNC VM 必须同时观察 `passed` 与 `outcome`；单一通过率会把正确拒绝和错误输出混为一类。

## 实现与验证

- `VerificationResult` 增加 `status`，每次 `AttemptRecord` 保存同一状态。
- `ExecutionFailed` 增加 `status` 和 `step_id`，失败报告仍保留已执行步骤。
- `contract_conflict` 与 `unsupported` 不消耗剩余重试预算。
- `CapabilityError` 在步骤边界转换为 `capability_error`。
- `BenchmarkResult` 增加 `outcome`，汇总报告按状态计数，命令行失败列表显示状态标签。
- `run` 与 `ask` 的失败信息也显示机器状态。
- 103 项单元测试通过；Python 模块编译和两份新增 JSON 语料检查通过。

## 限制与下一步

当前状态仍是字符串，尚未形成带版本的公共协议；规则组合出现多个失败时，状态优先级也只对 `relations_valid` 的确定性结论做了明确处理。`execution_error` 目前主要在 benchmark 边界归类，普通 VM 调用者仍需自行处理非 `ExecutionFailed` 异常。

本实验只建立了路由所需的观测信号，还没有自动切换能力。下一步应冻结结果到动作的策略：`contract_conflict` 必须停止；`unsupported` 可以交给支持并列或更广语义的验证能力；`capability_error` 可以尝试同契约的替代能力；`verification_failed` 先使用步骤重试预算，耗尽后再决定是否升级模型。还需要记录每次路由选择的能力、代价和最终验证结果，避免 fallback 把安全拒绝重新解释成自由生成任务。

## 复现

```bash
python3 -m experiments.execution_outcome_audit --mode generic --output execution-outcome-generic.json
python3 -m experiments.execution_outcome_audit --mode typed --output execution-outcome-typed.json
python3 -m unittest discover -s tests
python3 -m vdnc_vm benchmark benchmarks/relation-safe-rejection.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 --compiler-attempts 1 --timeout-seconds 30 --skip-warmup --output relation-safe-rejection-outcomes.json
```

这些命令都不需要连接 Ollama；最后一条保留模型名称只为沿用统一 benchmark 格式，`--skip-warmup` 加上确定性编译和终止路径保证模型调用为零。
