# 实验 016：实体、指标与数值的绑定契约

## 研究问题

实验 015 剩余的错误放行，是数字都来自证据，但被分配给错误实体。VDNC VM 需要从“数字集合有来源”推进到“输出的每个量属于正确实体和指标”。本轮只验证事实绑定，不证明最快、最便宜等排名结论。

## 固定审计与结果

修改实现前冻结 `benchmarks/entity-metric-audit.json`，共 24 条，6 条正例、18 条负例。覆盖实体交换、价格交换、错误单位、缺少指标、重复声明、证据中的不确定或否定表达、误用元数据和其他依赖，以及正确的小数和单位等价表达。

| 验证方式 | 错误放行 / 18 负例 | 错误拒绝 / 6 正例 | 模型调用 |
| --- | --- | --- | --- |
| 原 `numbers_grounded` | 16 | 1 | 0 |
| 新 `entity_metrics_grounded` | 0 | 0 | 0 |

两份报告为 `entity-metric-baseline.json`、`entity-metric-binding.json`，语料 SHA-256 一致：`3a4204002f901a82769a57b78b561cfd29455b1f6ba449c80bb3dfd312e99530`。这是开发审计集，不是独立留出测试，零错误只适用于这组样本。

旧规则还错误拒绝了把 140 毫秒写成 0.14 秒的正例，因为数字表面值发生变化。新规则按类型化数量比较，接受等价换算，但拒绝 140 秒。换算移动 Decimal 的十进制指数，避免长数字被默认精度舍入。

## VM 实现

`vdnc_vm/facts.py` 提供受限事实解析，生成 `(entity, metric) → Quantity`。支持单个大写字母实体、延迟/响应时间、价格/成本、每次价格/成本；单位为毫秒、秒、元、元/次。时间统一为毫秒，每次金额与普通金额属于不同指标。显式指标必须与单位相容，省略指标时可由单位确定维度。重复或无法完整解析的证据会被拒绝。

新验收规则示例：

```json
{"type": "entity_metrics_grounded", "value": {"source": "evidence", "require_all": true}}
```

它只读取指定依赖的 `output`，不把该依赖的输入、验证描述或其他依赖当成补充事实。成稿沿用实验 015 的受控关系陈述与括号数值语法，逐项检查实体、指标和规范化后的数量。`require_all` 为真时，还检查源事实的所有实体指标是否齐全；为假时允许省略，但出现的量必须正确。未知实体、无单位数值、重复指标和不支持表达会返回验证失败。

确定性比较任务编译器自动加入该规则，替代原数字集合规则。若所有证据数字均被要求保留，则开启完整覆盖；对应纯数字 `contains_all` 项移交给类型化覆盖检查，避免同时要求正确换算和旧数字拼写，其他文本义务保留。这一处理尚未区分“保留数量语义”与“必须原样照抄数字拼写”的更细意图。

本轮没有新增能力步骤或模型调用。类型化事实在确定性验证器内部构造；现有任务依赖图和有限重试机制保持原样。手写旧字节码和模型编译路径不会自动获得新规则，需要显式添加；不能把整个系统的数字输出都视为已完成绑定验证。

## 回归发现与修正

第一轮旧写作集真实执行为 9/10：解析器没有支持“每次成本”，两方案题被拒绝。该失败保留在 `grounded-writing-entity-binding-regression.json`。

随后加入独立的 `price_per_call` 类型及“元/次”表达，没有将“每次”直接删掉。复验为 10/10，11 次模型调用、1 次重试，平均 1.67 秒/题，报告为 `grounded-writing-entity-binding-regression-v2.json`。额外重试来自三方案题首次输出不在受控语法内，第二次成功改为每个实体后附各自数值；这不能算作真实模型修复数值交换的证据。

重新编译并重验实验 014 的 22 条历史成功比较输出：21 条通过，1 条拒绝。被拒绝文本省略了源证据中的“每次”，只写“成本”。这不等于认定旧文本一定错误，而是新契约选择要求显式保留计量范围。该覆盖代价保留在绑定报告的 `replay` 字段中。

## 完整执行与测试

- gemma3:4b、temperature=0.2、seed=11/23/37：原六题 e2e 为 17/18，19 次模型调用、1 次重试，平均 1.43 秒/题。三方关系题全部一次通过。剩余失败仍是 seed 37 的“一项延期”不满足“1项延期”精确文本契约。报告为 `implicit-contract-entity-binding-multiseed.json`。
- 上述三 seed 执行发生在补充每次金额类型之前；补充后重新运行十题回归及全部单元测试，没有重复整个三 seed 实验。
- 79 项单元测试通过。新增 36 组实体名称与不同数值排列，分别断言正确绑定接受、循环交换数值拒绝；它们用于测试绑定规则，不验证测试文本中的排名词是否真实。
- 受控执行测试让写作能力第一次给 A 填入 B 的延迟，第二次按反馈修复。轨迹确认源证据执行一次、写作执行两次。这证明 VM 的局部修复路径，不证明真实模型修复必然成功。
- 时延未经交叉冷热平衡，不用于声称性能提升。

## 边界与下一步

本轮支持的是受控中文比较事实，不包含任意自然语言、负数、其他币种、每月价格、吞吐量、自由格式表格等。源证据无法解析时也会触发当前写作重试，但模型重写不能修复源证据；后续需要对“源证据不支持”和“生成结果错误”分型，避免无效重试。

还有独立缺口：正确绑定的数字与错误排名可以同时存在。例如 A 的延迟为 140 毫秒、B 为 80 毫秒，但契约要求 A 最快。当前 `relation_claim` 只确认成稿照契约表达，绑定规则只确认数字，没有从证据反证该关系。下一步应基于这些类型化事实计算关系，明确并列、比较对象及单位范围，并在生成前识别契约与证据冲突。

后续已在 [实验 017](experiment-017-relation-proof-and-deterministic-rendering.md) 实现三态关系证明、生成前 guard、生成后关系复核和受控比较的确定性成稿。开放域实体、指标与并列策略仍未覆盖。

## 复现

```bash
python3 -m experiments.entity_metric_audit --mode binding --output entity-metric-binding.json --replay-reports implicit-contract-relation-slots-multiseed.json relation-permutations-slots-multiseed.json grounded-writing-slots-regression.json
python3 -m unittest discover -s tests
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-implicit.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 23 37 --compiler-attempts 1 --timeout-seconds 30 --output implicit-contract-entity-binding-multiseed.json
```

审计的 `--mode baseline` 使用仍保留的原数字集合规则，可重现旧校验对照。审计和单元测试不需要 Ollama。
