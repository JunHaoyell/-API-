# 实验 021：能力契约指纹与调用前兼容检查

## 研究问题

实验 020 允许步骤按机器结果切换能力，但 `fallback_capabilities` 只包含名称。“都输出文本”不足以证明两个能力可替代：它们可能要求不同输入、依赖不同验证器，或者属于不兼容版本。

本实验研究接口级兼容边界：VM 能否用稳定指纹识别等价描述符，在处理器执行前阻止不匹配能力，并让缺失主能力只切换到与步骤声明匹配的替代能力。

## 契约描述符与指纹

能力契约包含四个必填语义字段：

```json
{
  "input_schema": "vdnc.text-step/v1",
  "output_schema": "vdnc.text-candidate/v1",
  "verifier_profile": "vdnc.acceptance/v1",
  "version": "1"
}
```

实现将对象按键排序，以紧凑 JSON 和 UTF-8 编码，再计算 SHA-256。字段顺序不影响指纹；输入、输出、验证器配置或版本的任一变化都会改变指纹。未知字段、缺失字段、空字符串和非对象描述符都会在加载字节码时失败。

当前几个内置能力的指纹为：

| 能力 | 指纹 |
| --- | --- |
| `model.text` | `sha256:bdd510d9f3af567a9cc51afea7824ead596e1bb026fdefcd669a8dda3d3bb3b9` |
| `tool.literal` | `sha256:5fe4f06b46d4e193ff1d9e6e4dcd01d936cf91a00ed089d2219c73beff3b1677` |
| `tool.relations` | `sha256:e7108f43d0c3614cbe81c421aaeb2d79ba821c237cb9d744668d2779f3d0f768` |

字节码保存完整描述符，追踪保存实际注册能力的指纹。这样报告可以解释为何一次调用被允许，也能在描述符升级后重新计算并核对。

## 冻结兼容性审计

`benchmarks/capability-contract-compatibility.json` 包含 12 对描述符，覆盖字段顺序、不同名称下的相同接口、输入变化、输出变化、验证器变化、版本变化和 Unicode 标识。语料 SHA-256 为 `822c22ad8528bb6af54a9a4111d0410b6861373eefa7c717c42040ad11932135`。

| 兼容判定 | 错误 | 模型调用 |
| --- | ---: | ---: |
| 只比较输出 Schema | 5/12 | 0 |
| 比较完整规范化指纹 | 0/12 | 0 |

浅层方法错误接受了输入不同、验证器不同或版本不同的能力。指纹方法只接受四个字段全部一致的描述符，同时正确处理键顺序和中文标识。详细结果为 `capability-contract-output-only.json` 和 `capability-contract-fingerprint.json`。

## 运行时强制执行

能力注册中心现在把处理器和 `CapabilityContract` 一起注册。严格步骤调用某个能力前，注册中心先检查预期指纹：

- 能力不存在：记录 `unavailable`，路由器可以检查下一替代能力；
- 已安装但没有描述符：记录 `descriptor_missing`，处理器不执行；
- 描述符指纹不同：记录 `mismatch`，处理器不执行；
- 指纹相同：记录 `verified`，随后才执行处理器；
- 旧步骤没有契约描述符：记录 `legacy_unchecked`。

`benchmarks/capability-contract-enforcement.json` 冻结五个运行场景。运行结果为 5/5，语料 SHA-256 为 `013635b0004cc1446e88006fa6d74af146e8bcaa29e9293486cbc79fb20273db`。详细报告 `capability-contract-enforcement-results.json` 保存了每个处理器的调用计数：指纹不符和描述符缺失案例的目标处理器调用次数都是零；一个三能力案例会先从不可用主能力切换，跳过不匹配替代，再由匹配替代完成。

步骤追踪和候选追踪都新增 `contract_status` 与 `contract_fingerprint`。成功步骤还保存 `selected_contract_fingerprint`，下游证据携带实际能力及其指纹。缺失或不匹配仍使用实验 020 的 `capability_error` 路由语义，因此可以继续寻找下一项，但不能产生候选绕过验收。

## 编译器严格化与兼容迁移

语义编译器会自动为所有内置能力附上注册契约。若模型生成替代能力列表，编译策略会检查主能力和每个替代能力均在允许列表内，并要求所有指纹与步骤契约一致。能力特定的输入结构检查仍对每个替代能力执行。

手写的旧 0.1 字节码没有描述符时仍能运行，并在追踪中明确标记 `legacy_unchecked`。这保留了现有示例和历史 benchmark 的可执行性，但它不是严格兼容保证。新编译路径默认进入严格模式。

缺失主能力是一个特殊但必要的场景：注册中心无法从未安装能力读取描述符，因此以任务程序声明的契约作为预期值，只允许已安装且匹配的替代能力执行。

## 本地模型与回归结果

三 seed 模型回退使用严格的 `model.text` 契约重新运行：

| 通过率 | 模型调用 | 输入 Token | 输出 Token | 重试 | 能力切换 | 平均耗时 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3/3 | 3 | 261 | 15 | 0 | 3 | 0.93 秒 |

seed 11、23、37 都先记录缺失主能力为 `unavailable`，再记录 `model.text` 为 `verified`，一次生成后通过原 `equals` 验收。跳过预热后，三轮耗时约为 2.42、0.19、0.19 秒。报告为 `neural-capability-fallback-contract-results.json`。

原六题混合路径在 gemma3:4b、seed 11 下为 6/6，5 次模型调用，输入 1256 Token、输出 158 Token、零重试、一个零模型任务，平均 1.08 秒。13 个路由事件的契约状态全部为 `verified`。报告为 `implicit-contract-capability-contracts-seed11.json`。

关系排列集三个 seed 仍为 18/18、零模型调用；54 个步骤事件全部为 `verified`，报告为 `relation-permutations-capability-contracts.json`。安全拒绝集仍分别得到 `contract_conflict` 与 `unsupported`，四个已执行步骤事件全部匹配契约，报告为 `relation-safe-rejection-contracts.json`。

### 独立复现

用户随后通过一键脚本独立触发完整复现。所有稳定指标与参考运行一致：契约审计为 5/12 与 0/12，运行时强制检查为 5/5，模型回退为 3/3，六题混合路径为 6/6，关系排列为 18/18，安全拒绝分别产生 `contract_conflict` 与 `unsupported`，119 项单元测试通过。两组模型实验的调用数、Token 数和重试数也完全一致。

复现时模型回退平均 0.78 秒，六题混合路径平均 0.74 秒；参考运行分别为 0.93 秒与 1.08 秒。这一差异符合本地模型冷启动和机器负载波动，因此耗时只作为观测值，不作为语义复现条件。复现产物保存在 `reproduction-021/`。

安全拒绝集在 benchmark 汇总中显示 0/2 和“失败”，因为两个案例都故意提供矛盾或无法判定的关系要求；其期望结果正是 VM 在调用模型前停止。最终对照以机器状态码判断，所以两例均算复现一致。

## 测试

- 119 项单元测试通过。
- 指纹测试确认键顺序不影响结果，并检查四个字段的敏感性。
- 格式测试拒绝缺失、空值、未知字段和错误类型。
- 运行时测试确认匹配回退成功，不匹配和无描述符处理器不会执行。
- 编译器对所有内置步骤自动附加描述符，并继续执行原能力输入策略。
- Python 模块编译和新增 JSON 语料检查通过。

## 限制与下一步

当前 `input_schema` 和 `output_schema` 是稳定标识符，还没有对应的可执行 JSON Schema；运行时比较的是声明身份，没有逐字段验证实际输入和输出。`verifier_profile` 也是粗粒度标识，动态 `acceptance` 没有进入能力指纹，不过能力回退期间同一个步骤对象会保留完全相同的验收规则。

指纹证明两个声明相同，不能证明实现遵守声明。注册者仍可以给恶意处理器附上虚假描述符，能力制品也没有哈希、签名、发布者身份或信任根。手写旧程序还可以选择 `legacy_unchecked`。

下一步应把 Schema 标识符解析为实际可执行结构验证，并把能力描述符、实现制品哈希、发布者和验证器版本组成可签名 manifest。严格运行模式应拒绝 `legacy_unchecked`。在可信兼容集合建立后，再加入任务级模型调用、Token、时间和内存预算，防止多个兼容 fallback 逐个耗尽资源。Schema 执行边界已在[实验 022](experiment-022-executable-schema-boundaries.md)实现并验证。

## 复现

一键运行全部实验并自动对照稳定指标：

```bash
python3 -m experiments.reproduce_experiment_021
```

新结果写入 `reproduction-021/`，不会覆盖本文引用的原始结果。只验证不调用模型的部分可加 `--skip-model`。耗时受冷启动和机器负载影响，不作为一致性条件。

等价的分步命令：

```bash
python3 -m experiments.capability_contract_audit --mode output-only --output capability-contract-output-only.json
python3 -m experiments.capability_contract_audit --mode fingerprint --output capability-contract-fingerprint.json
python3 -m experiments.capability_contract_enforcement --output capability-contract-enforcement-results.json
python3 -m vdnc_vm benchmark benchmarks/neural-capability-fallback.json --models gemma3:4b --modes vdnc --temperature 0.2 --seeds 11 23 37 --skip-warmup --output neural-capability-fallback-contract-results.json
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-implicit.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 --compiler-attempts 1 --timeout-seconds 30 --skip-warmup --output implicit-contract-capability-contracts-seed11.json
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-relation-permutations.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 23 37 --compiler-attempts 1 --timeout-seconds 30 --skip-warmup --output relation-permutations-capability-contracts.json
python3 -m unittest discover -s tests
```

两条 gemma3:4b 命令只连接本机 Ollama，其余命令不需要模型或网络。所有实验均不使用云端 API。
