# 实验 023：Schema 完整性加固

## 研究问题

实验 022 已经把能力契约从“只核对描述符”推进到“执行输入、输出 Schema”，但后续对抗检查发现：如果 Schema 文档本身可被改变，或者受限 Schema 方言允许约束被静默忽略，那么所谓可执行边界仍可能被绕过。

本实验只研究 Schema 解释器自身的完整性，不增加模型调用，也不改变任务语义。目标是验证四类实现层攻击是否能从“可绕过”变成“保守拒绝”。

## 发现的四个漏洞

### 1. 注册后外部对象可修改

旧实现直接保存调用方传入的字典引用。攻击者可以先注册 `{"type":"string","enum":["ok"]}`，随后在原对象中把 `"evil"` 加入枚举。注册中心会立即采用被修改后的约束，等价于在验证策略已生效后偷偷改规则。

### 2. 不适用关键字会被静默忽略

旧实现允许 `{"type":"string","required":["secret"]}` 这类文档通过注册。由于 `required` 只在值为对象时执行，字符串值会直接绕过该约束。文档表面上声明了限制，运行时却没有真正执行。

### 3. 默认注册中心共享嵌套 Schema 对象

旧的默认构造流程把同一组内置字典对象注册到多个 `ExecutableSchemaRegistry`。修改一个注册中心内的嵌套 Schema，可能同时改变另一个注册中心的验证行为，形成跨实例污染。

### 4. Python 相等语义污染 JSON 枚举

旧实现使用 `value not in schema["enum"]`。在 Python 中 `True == 1`，因此 `{"enum":[1]}` 会错误接受布尔值 `True`。对一个声明式 JSON 风格契约而言，布尔和数字必须保持类型区分。

## 实现

`vdnc_vm/schema_validation.py` 做了四项加固。

第一，注册时对 Schema 做深拷贝，注册中心内部使用私有 `_schemas` 保存文档；公开的 `schemas` 属性只返回防御性副本。调用方在注册后修改原字典，或者修改从注册中心读取到的副本，都不能改变后续验证语义。

第二，Schema 文档注册阶段新增关键字适用性检查：`required`、`properties`、`additionalProperties` 只能用于显式 `object`；`items`、`minItems` 只能用于显式 `array`；`minLength`、`pattern` 只能用于显式 `string`。如果约束会因为实例类型而被静默忽略，文档直接注册失败。

第三，默认内置 Schema 改成每次由 `_make_builtin_executable_schemas()` 重建。公开的 `BUILTIN_EXECUTABLE_SCHEMAS` 仅作为兼容性检查快照，`build_default_schema_registry()` 不再信任这个可变全局对象。因此修改公开快照也不能污染以后创建的默认注册中心。

第四，枚举比较改成 `_json_equal()`。布尔值与数字严格区分；数字 `1` 与 `1.0` 仍按 JSON 数值语义视为同一个数值；数组和对象递归进行类型敏感比较。

另外新增 `ExecutableSchemaRegistry.digest()`，用规范化 JSON 和 SHA-256 计算 Schema 内容摘要。实验 023 只验证摘要稳定性，尚未把摘要写入能力契约指纹；它为后续内容寻址 manifest 做准备。

## 对抗集

`benchmarks/schema-integrity-hardening.json` 固定四个漏洞场景。实验脚本同时实现一个最小的实验 022 旧行为注册中心和当前加固注册中心，避免仅通过阅读新代码推断结果。

| 场景 | 实验 022 行为 | 实验 023 加固 |
| --- | --- | --- |
| 注册后修改原 Schema | 接受恶意新枚举值 | 拒绝 |
| string + required | 注册成功且约束被忽略 | 注册阶段拒绝 |
| 默认注册中心共享污染 | 第二个实例被连带修改 | 第二个实例保持严格 |
| enum `[1]` + `True` | 错误接受 | 拒绝 |

冻结语料 SHA-256：`6818b13cf0e7e35f77cee5faa20d0198f19c3261a5f0d8f4b9e4396aa5d5dbea`。

实验结果：

- 旧边界：4/4 场景可绕过；
- 加固边界：0/4 场景可绕过；
- 模型调用：0；
- 单元测试：133 项全部通过。

## 回归范围

此次变更只收紧 Schema 文档的生命周期与解释规则，没有改变内置能力的合法 Schema。现有测试覆盖输入拒绝、输出回退、未知 Schema 保守停止、关系验证、依赖角色、执行结果路由、能力契约和实体指标等路径，133 项全部通过。

新增测试还验证：

- 调用方原始 Schema 对象在注册后变异不会影响注册中心；
- `schemas` 属性返回值被修改不会影响内部文档；
- 修改公开内置 Schema 快照不会污染新默认实例；
- 不适用关键字会在注册阶段失败；
- `enum` 不再把 `True` 当成数字 `1`；
- Schema 内容摘要对对象键顺序稳定。

## 结论与仍未解决的问题

实验 022 证明“能力调用值要经过 Schema”；实验 023 进一步证明“Schema 自己也必须是不可被悄悄改变、且不会静默失效的验证程序”。否则，调用边界仍可以被修改验证规则本身绕过。

这一步仍没有解决两个更高层问题。第一，能力契约指纹目前引用 Schema ID，而不是 Schema 内容摘要；恶意部署环境如果在能力安装前以同一 ID 提供不同文档，接口指纹仍可能看起来一致。第二，`verifier_profile` 仍只是契约描述字段，运行时尚未独立证明验收规则真的执行了该 profile 的语义。

因此下一步应做两件事：把输入、输出 Schema 的规范化摘要加入能力 manifest，并让运行时对 `verifier_profile` 执行独立、不可由任务 acceptance 替换的校验。之后再研究实现制品摘要、发布者身份和签名链。

## 复现

完整复现实验 023：

```bash
python3 -m experiments.reproduce_experiment_023
```

只运行两组对抗实验：

```bash
python3 -m experiments.schema_integrity_hardening \
  --mode legacy --output schema-integrity-legacy.json

python3 -m experiments.schema_integrity_hardening \
  --mode hardened --output schema-integrity-hardened.json
```

重新运行全部单元测试：

```bash
python3 -m unittest discover -s tests
```
