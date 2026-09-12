# 实验 018：任务图中的控制依赖与数据依赖

## 研究问题

实验 017 的关系 guard 只负责决定后续步骤能否执行，其证明轨迹不应成为写作素材。最初的临时修复由 Ollama 后端按能力名 `tool.relations` 隐藏输出。这把数据流语义绑定到具体工具名：其他 guard 会泄露，而真正需要消费关系结构的步骤又会丢失数据。

本实验把依赖用途加入任务字节码和运行时，研究 VM 能否在保持旧程序兼容的同时，明确隔离控制输出。

## 固定信息流审计

实现前冻结 `benchmarks/dependency-role-audit.json`，共 12 条边。它交叉覆盖自定义策略、关系工具、模型 judge、数学阈值、记录策略等控制输出，以及 literal、关系结构、模型草稿、解析器和模板等数据输出。

| 判定方法 | 可见性错误 | 模型调用 |
| --- | ---: | ---: |
| 按能力名隐藏 `tool.relations` | 7/12 | 0 |
| 显式依赖角色 | 0/12 | 0 |

报告为 `dependency-role-baseline.json` 和 `dependency-role-typed.json`，语料 SHA-256 均为 `ba09dda5c5f77ca47091619ef76c8066628dec548d19d20be918151f3c6d8647`。这组审计直接编码了预期角色，用于验证语义一致性，不代表真实任务分布。

旧启发式的七个错误包括两类：自定义 guard、模型 judge、数学阈值、授权结果和记录策略会被暴露；作为下游数据使用的两个关系工具结果反而会被删除。显式角色不再依赖能力名称。

## 字节码与运行时语义

步骤新增可选字段：

```json
{
  "id": "write",
  "capability": "tool.comparison_text",
  "depends_on": ["evidence", "relation_guard"],
  "control_dependencies": ["relation_guard"]
}
```

`depends_on` 仍表示全部执行依赖，用于拓扑排序和失败传播。`control_dependencies` 必须是其中无重复的子集。运行时计算 `data_dependencies = depends_on - control_dependencies`，只把数据依赖的证据对象交给能力和该步骤的验收规则。控制步骤仍会出现在执行报告和追踪中，但其输出不会进入消费者上下文。

旧字节码没有 `control_dependencies` 时，所有 `depends_on` 仍是数据依赖，行为保持兼容。格式扩展仍使用版本 0.1，因为是可选且向后兼容的字段；正式格式稳定前需要决定是否采用语义版本和迁移规则。

关系编译路径现在明确声明 `relation_guard` 为控制依赖、`evidence` 为数据依赖。`tool.comparison_text` 不再读取 guard 输出；它能够运行本身就表示所有前序依赖已执行并通过。编译器策略仍检查 guard 确实来自 `tool.relations`，并且 source 和 claims 与成稿能力一致，防止任务程序用普通步骤冒充 guard。

Ollama 后端中按 `capability == "tool.relations"` 过滤上下文的代码已删除。相同的隔离适用于所有能力，而不只适用于模型提示。`numbers_grounded` 等验证器也看不到控制输出，因此不能利用 guard 中碰巧出现的数字通过来源验证。

语义编译提示同步加入 `control_dependencies`、相关能力和验收规则的格式说明。模型生成的旧式程序仍合法；模型只有明确声明控制字段才获得隔离语义。

## 测试与端到端结果

- 98 项单元测试通过。
- 兼容测试确认旧 `depends_on` 全部成为数据依赖。
- 格式测试拒绝未在 `depends_on` 声明的控制边、重复依赖、重复控制边和错误字段类型。
- 能力名称变形测试确认：`tool.relations` 可以作为数据可见，自定义 `tool.policy` 可以作为控制隐藏。
- 失败控制步骤会终止消费者，消费者调用次数为零。
- 控制输出中的数字不能成为下游 `numbers_grounded` 的证据。
- 关系名称排列集三 seed 为 18/18，全部零模型调用，报告为 `relation-permutations-typed-dependencies.json`；使用 `--skip-warmup`，没有连接 Ollama。
- gemma3:4b 的原六题 seed 11 混合执行为 6/6、5 次模型调用、零重试、1 个零模型任务，报告为 `implicit-contract-typed-dependencies-seed11.json`。该单 seed 冒烟检查不证明模型路径的采样稳定性；此前实验 017 已提供三 seed 结果。

## 限制与下一步

当前角色是步骤级二分：某个依赖对一个消费者要么提供完整证据对象，要么只负责控制。尚不支持字段级投影、脱敏视图、只提供证明摘要或数据与控制同时使用的显式双角色。依赖输出仍保存在全局执行报告中，因此这是一种能力上下文隔离，不是日志保密或多租户安全边界。

运行时还把 guard 的 `contradicted` 和 `unsupported` 都包装为通用 `ExecutionFailed`。这使 benchmark 无法区分安全拒绝、能力覆盖不足和真正执行错误。下一步应给验证结果与执行失败增加机器可读状态，并研究路由器能否针对“无法支持”选择其他能力，而对“证据矛盾”立即停止。

## 复现

```bash
python3 -m experiments.dependency_role_audit --mode capability-heuristic --output dependency-role-baseline.json
python3 -m experiments.dependency_role_audit --mode typed-edge --output dependency-role-typed.json
python3 -m unittest discover -s tests
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-relation-permutations.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 23 37 --compiler-attempts 1 --timeout-seconds 30 --skip-warmup --output relation-permutations-typed-dependencies.json
```

以上命令均不需要启动 Ollama。混合模型冒烟报告需要本地 gemma3:4b，命令与实验 017 的原六题命令相同，将 seeds 改为 11 即可。
