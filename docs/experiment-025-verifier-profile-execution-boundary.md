# 实验 025：Verifier Profile Execution Boundary

## 研究问题

实验 024 已经把抽象 capability identity、完整契约以及输入/输出 Schema 内容绑定进 Capability Manifest。但 `CapabilityContract.verifier_profile` 仍只是一个字符串，例如：

```text
vdnc.acceptance/v1
vdnc.relations-valid/v1
vdnc.grounded-comparison/v1
```

024 的运行时在 handler 返回后仍直接执行：

```python
normalize_for_rules(output, step.acceptance)
verify(output, step.acceptance, context)
```

因此旧边界实际上只证明“契约里写了某个 verifier 名称”，没有证明：

1. 这个 verifier profile 的语义是否真实安装；
2. 同一个 profile ID 是否仍对应原来的规则政策；
3. 任务是否删除了 profile 所要求的最低验收规则；
4. 运行时是否真的通过该 profile 执行验证，而不是继续绕回通用 `verify()`。

实验 025 研究：

> 能否把 verifier profile 变成独立、内容绑定、执行时强制的验证边界，使 verifier 的存在、语义、规则最低要求和实际执行都参与 capability grant？

## 关键设计

新增 `vdnc_vm/verifier_profiles.py`，把 verifier 定义成**声明式语义描述**，而不是任意 Python callback。

当前 profile 描述包含：

```json
{
  "profile_version": "1",
  "profile_id": "vdnc.relations-valid/v1",
  "engine_id": "vdnc.rule-engine/v1",
  "normalizer_id": "vdnc.rule-normalizer/v1",
  "min_rules": 1,
  "required_rule_types": ["relations_valid"],
  "allowed_rule_types": ["..."]
}
```

Profile 采用 UTF-8、对象键排序和紧凑 JSON 规范化后计算 SHA-256。当前三个内置 profile 的摘要为：

- `vdnc.acceptance/v1` → `sha256:245e548f70493ebdf73931d8fd877967d646307283cd65d21085304233052989`
- `vdnc.relations-valid/v1` → `sha256:0ed13d67c8524fae4d140697579152dc52fd7ea962fc9921833584458d18dd30`
- `vdnc.grounded-comparison/v1` → `sha256:1c0835f7ad80c67c53c042c08a713320a2150c344d6978417373f9944bccd9b3`

这里刻意没有把一个 Python 函数名或内存地址当成“验证器身份”。Profile 绑定的是可规范化的验证策略数据，以及它所依赖的 trusted engine / normalizer 标识。底层 rule engine 本身仍属于当前原型的 TCB，这个边界在本实验中不做远程证明或二进制证明。

## Manifest v2

为了让 verifier 语义真正参与 capability identity，Capability Manifest 从实验 024 的 v1 升级到 **v2**，新增：

```json
"verifier_profile_sha256": "sha256:..."
```

示意：

```json
{
  "manifest_version": "2",
  "capability_id": "tool.math",
  "contract": {
    "input_schema": "vdnc.math-expression/v1",
    "output_schema": "vdnc.decimal-text/v1",
    "verifier_profile": "vdnc.acceptance/v1",
    "version": "1"
  },
  "input_schema_sha256": "sha256:...",
  "output_schema_sha256": "sha256:...",
  "verifier_profile_sha256": "sha256:245e548f70493ebdf73931d8fd877967d646307283cd65d21085304233052989"
}
```

当前 `tool.math` 的 v2 manifest digest 为：

`sha256:61c2d31500cdb4b177b308f11e41061f20fcc2f157f9434ea1ae17a3a6641489`

这意味着：同一个 `verifier_profile` 字符串如果指向不同语义，manifest identity 会改变。

## 运行时强制顺序

严格步骤现在按以下顺序执行：

1. 找到候选 capability implementation；
2. 核对 capability contract；
3. 核对 Capability Manifest digest；
4. 重新核对输入/输出 Schema 内容摘要；
5. 查询 manifest 中声明的 verifier profile；
6. 核对当前安装 verifier profile digest；
7. 在 handler 前验证当前 `acceptance` 是否满足 profile 的最低政策；
8. 执行输入 Schema；
9. 调用 handler；
10. 执行输出 Schema；
11. 通过绑定的 verifier profile 执行 normalizer + rule engine；
12. 只有 profile 返回通过，结果才取得 verified capability result。

因此执行授权现在不再是：

```text
verifier_profile string exists
        ↓
call generic verify()
```

而是：

```text
profile installed
+ profile digest matches manifest
+ task rules satisfy profile policy
+ bound profile actually executes
+ verification result passes
        ↓
verified capability result
```

## 当前内置 Profile 最低政策

### `vdnc.acceptance/v1`

- 至少 1 条 acceptance rule；
- 允许当前受支持的确定性规则集合。

这堵住了旧实现中的 vacuous verification：空规则集合会让 `verify()` 返回通过。

### `vdnc.relations-valid/v1`

- 至少 1 条规则；
- 必须包含 `relations_valid`。

因此不能把关系真值检查偷换成单纯 `non_empty`。

### `vdnc.grounded-comparison/v1`

- 至少 2 条规则；
- 必须包含 `entity_metrics_grounded`；
- 必须包含 `relations_grounded`。

因此 grounded comparison 不能删除实体指标绑定或关系接地中的任意一层。

## 冻结对抗审计

`benchmarks/verifier-profile-boundary.json` 固定 10 个案例：8 个对抗样例，2 个正向控制。

八个对抗场景：

1. verifier profile 文档完全缺失；
2. 同 profile ID 把 `min_rules` 降为 0；
3. 同 `relations-valid` ID 删除强制 `relations_valid`；
4. 任务删除全部 acceptance rules；
5. 把 `relations_valid` 换成 `non_empty`；
6. grounded comparison 删除 grounding rules；
7. 同 profile ID 把 engine identity 降级；
8. 同 profile ID 替换 normalizer identity。

两个正向控制：

- 合法 generic equality verification；
- 合法 `relations_valid` verification。

冻结语料 SHA-256：

`6e899238768446a8cec075323e04e9f57f8818204b4f65e4dc1c3b12ef1b101a`

结果：

| 边界 | 对抗样例错误放行 | 正向控制误拒绝 | 总不一致 |
| --- | ---: | ---: | ---: |
| 实验 024 直接 generic verify | 8/8 | 0/2 | 8/10 |
| 实验 025 profile-bound verifier | 0/8 | 0/2 | 0/10 |

两组模型调用数均为 0。

## 运行时强制实验

`benchmarks/verifier-profile-enforcement.json` 固定 7 个运行时场景，语料 SHA-256：

`bd22d81bfb505f76c7359588ed8be3f6812c14dc986155032360942d8196e94c`

结果：**7/7 通过**。

其中 4 个必须在 handler 前拒绝的场景：

- acceptance rules 被删除；
- relation verifier 被弱规则替换；
- live verifier profile 被删除；
- 同 ID verifier profile 被弱化。

这 4 个场景的 handler 调用总数：**0**。

另有 3 个场景本来就必须执行 handler 才能验证输出：

- 合法 math output；
- relation handler 返回 `unsupported`；
- relation handler 返回 `supported`。

预期 verifier profile 执行次数：3；实际执行次数：**3**。

这里必须区分两个阶段：

```text
Verifier readiness / policy failure
→ handler 前停止

Output semantic verification failure
→ handler 已经产生候选输出
→ 但 capability grant 不发生
```

所以本实验不错误声称“所有 verifier 失败都能在 handler 前发现”。只有可预检的 profile identity / availability / rule-policy 问题可以前置；真正依赖输出内容的 verifier 必须在 handler 返回后执行。

## 执行追踪

运行时追踪新增：

- `verifier_status`
- `verifier_profile_digest`
- `selected_verifier_profile_digest`

成功证据包也会保留实际 verifier profile digest。这样后继步骤不只知道“前一步 verified”，还能够知道它经过哪个内容绑定 verifier profile。

常见状态：

- `verified`：profile 内容匹配且规则政策满足；
- `verifier_unavailable`：profile 未安装；
- `binding_mismatch`：同 ID profile 内容与 manifest digest 不一致；
- `policy_failed`：任务规则不满足 profile 最低要求；
- `error`：verifier engine 执行失败；
- `legacy_unchecked`：旧无契约程序继续走兼容路径。

## 回归

新增 12 项 verifier-profile 单元测试。

全项目：**155/155 单元测试通过**。

同时重新运行实验 024：

- legacy manifest：8/8 对抗样例错误放行；
- hardened manifest：0/8；
- 2/2 正向控制保持可用；
- runtime enforcement：6/6；
- 应拒绝 handler 调用：0。

说明 Manifest v2 的升级没有破坏实验 024 要证明的内容绑定性质。

## 本实验支持的安全不变量

```text
verifier profile name alone != verifier execution authority
```

以及：

```text
no installed matching verifier profile
OR verifier semantics digest mismatch
OR acceptance violates bound profile policy
        ↓
no handler execution for preflight-detectable failures
```

最终候选输出还必须满足：

```text
bound verifier profile actually executed
+ verifier result passed
        ↓
capability result may be granted
```

因此 025 把原来的口号推进成了更可测试的运行时性质：

> Verification is part of execution authority, not merely contract metadata.

## 尚未解决的问题

实验 025 仍没有解决以下问题：

1. **模型 / Adapter / ONNX / WASM 等 implementation artifact 尚未绑定。** 当前我们知道接口、Schema 和 verifier 是谁，但还不能证明实际执行的模型文件就是授权制品。
2. **Verifier engine 自身仍属于本地 trusted computing base。** Profile digest 绑定的是声明式 verifier policy，不是对 Python 解释器或 VM 二进制做 remote attestation。
3. **没有发布者身份。** SHA-256 仍只能证明内容一致，不能证明是谁授权发布。
4. **Task-level acceptance 的具体值尚未进入独立签名任务契约。** Profile 可以要求必须存在某类规则，但“equals 84”中的 `84` 是否来自可信编译过程，是后续 task/program integrity 问题。
5. **还没有自动 capability resolver。** 当前候选名称仍由程序给出。

因此下一步最合理的是：

**实验 026：Artifact Identity Binding**

把具体 implementation artifact 的内容摘要和类型绑定到 capability implementation，使“manifest 合法、verifier 合法、但底下模型/WASM 被替换”的情况无法取得执行权。

## 复现

一键运行：

```bash
python3 -m experiments.reproduce_experiment_025
```

分步运行：

```bash
python3 -m experiments.verifier_profile_boundary \
  --mode legacy --output verifier-profile-legacy.json

python3 -m experiments.verifier_profile_boundary \
  --mode hardened --output verifier-profile-hardened.json

python3 -m experiments.verifier_profile_enforcement \
  --output verifier-profile-enforcement.json

python3 -m unittest discover -s tests
```

全部实验均为确定性本地代码，模型调用数为 0，不使用云端 API。
