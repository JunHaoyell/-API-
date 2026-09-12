# 实验 022：可执行 Schema 能力边界

## 研究问题

实验 021 能证明步骤与已安装能力声明了相同接口，但不能证明处理器实际遵守接口。只要处理器挂上正确的契约描述符，它仍可接收畸形输入或返回错误类型；宽松的文本验收规则甚至可能把 Python 对象转成字符串后误判为通过。

本实验检验两个调用边界：VM 能否在处理器执行前拒绝不符合 `input_schema` 的调用，并在验收规则运行前拒绝不符合 `output_schema` 的返回值。另一个问题是，输出违约后能否安全切换到同契约替代能力，而输入违约是否会停止而不通过替代能力绕过。

## 实现

`vdnc_vm/schema_validation.py` 新增本地可执行 Schema 注册中心。当前支持一个刻意受限的结构化方言：`type`、`required`、`properties`、`additionalProperties`、`items`、`minItems`、`minLength`、`enum` 和 `pattern`。注册时遇到未知关键字、错误类型、重复必填字段或非法正则会直接失败，避免静默忽略约束。

七个内置能力契约引用的十个 Schema ID 都有本地文档。输入 Schema 检查完整调用信封：`instruction`、`input`、已验证依赖 `context` 与 `feedback`。能力特定字段在 `input` 内继续检查，例如算术表达式必须为非空字符串、关系声明必须是非空对象列表、比较成稿必须同时引用证据和守卫。输出 Schema 区分文本、十进制文本、标量文本与关系评估对象。

执行顺序现在是：

1. 核对能力契约指纹；
2. 执行输入 Schema；
3. 调用能力处理器；
4. 执行输出 Schema；
5. 规范化候选并运行原步骤验收规则。

输入违约产生 `input_schema_failed`，处理器调用次数为零，即使存在替代能力也立即停止。输出违约产生 `output_schema_failed`，不重试同一实现；存在同契约替代能力时切换，否则停止。缺少 Schema 文档产生 `schema_unavailable` 并保守停止。

每个尝试和路由事件新增 `input_schema_status` 与 `output_schema_status`，取值包括 `valid`、`invalid`、`unavailable`、`not_checked` 和 `legacy_unchecked`。成功步骤传给下游的证据也带有输入与输出边界状态。

## 冻结对抗集

`benchmarks/executable-schema-boundaries.json` 固定 12 个场景，语料 SHA-256 为 `6e657b4ba663f38e27cd660b313b4d7655a27617f8a2ac1764a58171618adf50`。它包含三个合法调用，以及对象或列表冒充文本、数值冒充算术表达式、未声明输入字段、非十进制输出、缺失关系声明、畸形关系评估、未安装 Schema 和违约主能力回退等九个攻击场景。

| 边界 | 与预期不符 | 错误接受 | 错误选择实现 | 模型调用 |
| --- | ---: | ---: | ---: | ---: |
| 只核对实验 021 的描述符指纹 | 9/12 | 8 | 1 | 0 |
| 指纹 + 可执行 Schema | 0/12 | 0 | 0 | 0 |

仅指纹基线把八个应拒绝案例全部当作完成。例如 `{"value": "ok"}` 和 `["ok"]` 都不是文本候选，但转成字符串后仍能通过 `contains: ok`。在回退案例中，基线也错误选择了返回对象的主能力。可执行边界在验收前截获这些值，并由返回合法字符串的替代能力完成任务。

三个输入违约案例的处理器调用次数均为零。未安装 Schema 的案例同样在调用前停止。五个输出违约路由事件都先记录输入有效、输出无效；其中四个安全停止，一个切换到兼容实现。

详细结果为 `executable-schema-descriptor-only.json` 和 `executable-schema-results.json`。

## 真实模型与旧路径回归

严格 `model.text` 回退在 gemma3:4b 的 seed 11、23、37 下保持 3/3，使用 3 次模型调用、261 输入 Token、15 输出 Token、零重试和 3 次能力切换，平均 0.94 秒。三个缺失主能力事件没有运行 Schema；三个实际模型调用的输入与输出均为 `valid`。报告为 `neural-capability-fallback-executable-schemas.json`。

六题混合端到端回归保持 6/6，使用 5 次模型调用、1256 输入 Token、158 输出 Token、零重试和一个零模型任务，平均 1.13 秒。13 个实际执行事件的输入与输出全部为 `valid`。报告为 `implicit-contract-executable-schemas-seed11.json`。

关系排列回归保持 18/18、零模型调用，54 个执行事件的输入与输出全部有效。安全拒绝仍分别产生 `contract_conflict` 与 `unsupported`，四个实际执行事件的 Schema 全部有效，证明结构边界没有覆盖或改变后续的语义拒绝。报告为 `relation-permutations-executable-schemas.json` 和 `relation-safe-rejection-executable-schemas.json`。

## 测试

- 127 项单元测试通过。
- 嵌套错误会报告精确路径，例如 `$.input.expression`。
- 未知 Schema 关键字在注册时失败，未知 Schema ID 在调用时保守停止。
- 输入违约不会调用主处理器或替代处理器。
- 输出违约只调用坏处理器一次，并可切换到返回合法值的兼容能力。
- Python 模块编译、冻结对抗集和一键无模型复现通过。

## 结论与边界

能力指纹只回答“声明是否相同”，可执行 Schema 再回答“本次值是否符合声明”。两层必须同时存在：指纹防止把不同接口当作替代能力，边界验证防止同一接口下的实现违约。此次对抗集把接口层错误从 9/12 降为 0/12，并保持已有模型与确定性路径结果。

当前实现是受限的本地 Schema 方言，不宣称兼容完整 JSON Schema 标准。它只验证结构和局部值约束；算术安全性、依赖来源、关系真值和写作要求仍由编译策略、能力实现与验收器负责。

Schema 文档目前由 ID 在本地注册中心解析，契约指纹尚未包含 Schema 文档内容的摘要。实验 023 已修复注册后变异、跨实例共享污染、关键字静默失效和 Python 布尔/数值枚举混淆，但恶意环境仍可能在能力安装前以同一 ID 提供不同文档；旧程序也仍可通过 `legacy_unchecked` 跳过边界。下一步应把规范化 Schema 摘要纳入能力 manifest，并提供拒绝旧契约的严格执行模式。随后再把实现制品摘要、发布者身份和签名链加入同一个可验证 manifest。详见 [实验 023](experiment-023-schema-integrity-hardening.md)。

## 复现

完整复现并自动对照稳定指标：

```bash
python3 -m experiments.reproduce_experiment_022
```

结果写入 `reproduction-022/`。只运行无模型部分可加 `--skip-model`。分开运行核心对照：

```bash
python3 -m experiments.executable_schema_boundaries --mode descriptor-only --output executable-schema-descriptor-only.json
python3 -m experiments.executable_schema_boundaries --mode executable --output executable-schema-results.json
python3 -m unittest discover -s tests
```

模型命令只连接本机 Ollama；对抗集、确定性回归和测试不使用模型或云端 API。
