# 实验 017：关系证明、控制依赖与确定性成稿

## 研究问题

实验 016 已能检查输出中的实体、指标和数值绑定，但仍可能接受“数字绑定正确、排名结论错误”的契约。例如证据为 A 延迟 140 毫秒、B 延迟 80 毫秒，而任务契约要求 A 最快。旧执行器只检查成稿是否写出“A最快”，不会从证据反证契约。

本实验补充两个阶段：生成前证明关系契约是否受证据支持，生成后检查成稿实际声明的全部关系。进一步观察到，受控比较已经完全结构化时，继续调用模型重排文本会重新引入错误，因此增加确定性比较成稿能力。

## 固定关系证据审计

修改前冻结 `benchmarks/relation-evidence-audit.json`，包含 28 条：8 条证据支持、7 条证据矛盾、13 条当前语法无法判定。覆盖最快、最慢、最便宜、居中、两实体隐式比较、显式比较对象、单位换算、并列值、缺少指标、混合普通价格与每次价格、重复及不确定证据。

| 验证方式 | 错误放行 | 错误拒绝 | 三态分型错误 | 模型调用 |
| --- | ---: | ---: | ---: | ---: |
| 关系文字 + 数值绑定 | 17 | 0 | 17 | 0 |
| 类型化关系证明 | 0 | 0 | 0 | 0 |

两份报告为 `relation-evidence-baseline.json` 和 `relation-evidence-guard.json`，语料 SHA-256 均为 `2f2330ff42ad110ea9b100dae0488297189e7fef751883394ee0a022a6367d1e`。审计集参与实现开发，结果不能外推为开放域准确率。

## 三态关系证明

`vdnc_vm/relations.py` 从实验 016 的类型化事实计算关系，返回：

- `supported`：证据唯一支持契约关系；
- `contradicted`：相同类型事实明确给出相反结果；
- `unsupported`：当前无法安全决定，例如并列最快、三实体比较级缺少比较对象、混合不同计价范围或证据无法解析。

延迟越小表示越快，价格越小表示越便宜；居中仅接受三个数值各异的实体。比较级可在恰好两个实体时推断另一方，多实体时要求契约提供 `other`。最高级和居中使用整个同类型事实集合。并列值没有被强行解释为单一赢家。

确定性编译路径新增 `tool.relations` 步骤：

`evidence → relation_guard → write`

关系矛盾或无法判定时，guard 只有一次尝试，并在写作能力运行前终止。受控测试确认矛盾契约和并列契约的模型调用均为零。`tool.comparison_text` 的策略检查还要求证据来自 `tool.literal`，guard 来自 `tool.relations`，两者引用相同 source 和 claims；普通步骤伪造的 `{"status":"supported"}` 不能替代证明结果。

最终写作步骤同时使用 `relations_grounded`：它解析成稿中全部受控关系声明，再从指定证据重新计算。这样即使模型写出了契约要求的关系，又额外添加一个错误关系，也会被拒绝并只重试写作步骤。该机制仍局限于受控关系语法。

## 控制依赖污染

最初将完整 guard 输出作为普通依赖暴露给模型。guard 中每条证明都重复列出 A、B、C 的全部值，gemma3:4b 随后把三个实体的数值复制进每个关系括号。原六题三 seed 仍为 17/18，但关系题三次均需重试，总模型调用由 19 增至 22，平均 2.34 秒/题，详见 `implicit-contract-relation-guard-multiseed.json`。

这不是证明错误，而是任务图中两种依赖语义混淆：guard 决定写作是否获准执行，却不是写作素材。现在 guard 仍是执行依赖，并参与最终验证，但模型提示只接收内容证据，不接收详细证明轨迹。隐藏后结果恢复为 17/18、19 次模型调用、1 次重试、平均 1.32 秒/题，关系题三次均一次通过，报告为 `implicit-contract-relation-guard-hidden-multiseed.json`。

该实现目前依据能力名过滤提示上下文，尚未在字节码中显式声明“控制边”和“数据边”。后续应把依赖用途加入任务图类型系统，而不是让模型后端认识具体工具名。

后续已在 [实验 018](experiment-018-typed-dependency-roles.md) 增加向后兼容的 `control_dependencies`，由运行时统一隔离控制输出，并删除能力名过滤。

## 确定性比较成稿

真实回归又显示，关系、实体和数字都已证明后，4B 模型仍会省略“每次”、把分号放进括号，或把全部实体数值塞到最后一个关系中。中间报告 `grounded-writing-relation-guard-regression.json` 为 8/10；修复括号层级解析并强调计量范围后，`grounded-writing-relation-guard-regression-v2.json` 仍为 9/10。两份失败轨迹均保留。

因此新增 `tool.comparison_text`。它只在以下条件同时成立时接管最终步骤：

1. 类型化证据唯一支持全部关系契约；
2. 确定性候选成稿通过同一组完整验收规则；
3. 可信的证据步骤和关系 guard 都是其依赖。

它按契约顺序写关系，并在对应实体后列出该实体全部指标，例如：

`B更快（延迟85毫秒，成本0.07元/次）；A更便宜（延迟120毫秒，成本0.04元/次）。`

候选无法满足字符限制或其他写作义务时，编译器保留 `model.text`。模型回退不是运行时异常后的动态切换，而是编译时根据完整契约选择。确定性路径不再增加旧的差值计算步骤，因为关系 guard 已对相同类型化事实完成更强的比较证明；模型回退路径仍可保留差值步骤作为生成证据。

## 结果

| 集合 | 通过率 | 模型调用 | 重试 | 零模型任务 | 平均秒/题 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原六题三 seed，隐藏 guard、模型成稿 | 17/18 | 19 | 1 | 0 | 1.32 |
| 原六题三 seed，确定性比较成稿 | 17/18 | 16 | 1 | 3 | 1.20 |
| 六种实体排列 × 三 seed，旧模型成稿 | 17/18 | 21 | 3 | 0 | 3.04 |
| 六种实体排列 × 三 seed，确定性成稿 | 18/18 | 0 | 0 | 18 | 约 0.00 |
| 旧十题回归 seed 11，最终实现 | 10/10 | 8 | 0 | 2 | 2.62 |

对应报告为 `implicit-contract-deterministic-comparison-multiseed.json`、`relation-permutations-deterministic.json` 和 `grounded-writing-deterministic-comparison-regression-v2.json`。实体排列的确定性实验使用 `--skip-warmup`，没有启动 Ollama。最后一次十题回归运行时本机模型明显较慢，因此时延不应与此前运行直接比较；调用量和逐题零模型状态不受此影响。

原六题剩余失败仍是 seed 37 将“1项延期”改写为“一项延期”，与关系能力无关。确定性比较没有提高整套通过率，但消除了关系题的采样波动和三次模型调用。更新后的基准用 `tool.literal`、`tool.relations`、`tool.comparison_text` 作为受控比较任务的预期能力。

92 项单元测试通过。除固定审计外，测试覆盖 36 种实体及数值排列、矛盾和无法判定时生成前停止、额外错误关系的局部重试、伪造 guard、控制证明不进入模型提示、括号内分隔符、计量范围和确定性选择回退。

## 限制与下一步

当前关系证明只覆盖单个大写字母实体、延迟和两类价格指标。它没有处理负数、误差区间、缺失值策略、四个以上实体的中位概念、并列策略、效益型指标或自然语言实体。确定性成稿是受控格式，不等同于一般写作能力。

前置 guard 可以安全停止，却还不能给终端用户生成结构化的“契约与证据矛盾”说明；benchmark 也把这种安全拒绝统一记作失败。下一步应区分任务失败、能力不支持和契约冲突，并把状态纳入执行报告与路由策略。另一个优先项是让任务字节码显式区分控制依赖与内容依赖。

## 复现

```bash
python3 -m experiments.relation_evidence_audit --mode baseline --output relation-evidence-baseline.json
python3 -m experiments.relation_evidence_audit --mode guard --output relation-evidence-guard.json
python3 -m unittest discover -s tests
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-implicit.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 23 37 --compiler-attempts 1 --timeout-seconds 30 --output implicit-contract-deterministic-comparison-multiseed.json
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-relation-permutations.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 23 37 --compiler-attempts 1 --timeout-seconds 30 --skip-warmup --output relation-permutations-deterministic.json
```

前两项、单元测试和最后一项不需要 Ollama。
