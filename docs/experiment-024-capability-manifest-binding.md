# 实验 024：Capability Manifest 内容绑定

> **历史格式说明：** 实验 024 原始结果使用 Manifest v1。实验 025 为绑定 verifier profile 语义把当前运行时升级为 Manifest v2；024 的冻结攻击语料和 8/8 → 0/8 结论在新代码中重新运行仍保持一致。

## 研究问题

实验 021 已经证明，完整能力契约指纹比只比较输出 Schema 更可靠；实验 022 把 Schema 从字符串标识推进成真正执行的输入/输出边界；实验 023 又证明 Schema 文档自身不能被外部变异或静默失效。

但 023 仍留下一个关键漏洞：`CapabilityContract` 只保存 `input_schema` 和 `output_schema` 的 **ID**。如果部署环境在能力注册前给同一个 Schema ID 安装了不同内容，契约指纹仍然完全相同。换句话说，旧边界可以证明“双方都说自己使用 `vdnc.math-expression/v1`”，却不能证明“双方看到的是同一个 `vdnc.math-expression/v1` 内容”。

实验 024 研究的问题是：

> 能否把抽象 capability identity、契约、输入 Schema 内容、输出 Schema 内容和 verifier profile 绑定成一个规范化 manifest，使任何重新拼装、替换或降级都在 handler 执行前失败，同时不把具体实现名称硬编码进 capability identity？

本实验只研究 **内容完整性和绑定关系**。这里的 cryptographic binding 指 SHA-256 内容摘要，不代表已经完成发布者签名、证书链或可信根验证。

## Manifest 格式

新增 `CapabilityManifest`：

```json
{
  "manifest_version": "1",
  "capability_id": "tool.math",
  "contract": {
    "input_schema": "vdnc.math-expression/v1",
    "output_schema": "vdnc.decimal-text/v1",
    "verifier_profile": "vdnc.acceptance/v1",
    "version": "1"
  },
  "input_schema_sha256": "sha256:8900a092ebd8b6570b86d1bac43c2ddd33715741c12a2560fb6df85b0c2c7214",
  "output_schema_sha256": "sha256:df52bbadde6188db3e03f9540a1534f9ac8aaf44f0b1127ac78658e1cae99fa2"
}
```

Manifest 使用 UTF-8、对象键排序和紧凑 JSON 规范化后计算 SHA-256。当前 `tool.math` 的 manifest digest 为：

`sha256:414e09736d2c52a35877fe8ea0e188b81e991704803cc8b206663bd5f5d2337f`

`capability_id` 表示抽象能力身份，**不等于注册中心里的具体实现名称**。例如 `math.fast` 和 `math.portable` 可以分别注册为不同 handler，但只要二者声明并实际满足同一个 `tool.math` manifest，就可以作为同一抽象能力的候选实现。这一点是后续 capability resolution 的必要基础。

## 运行时强制顺序

对于带 manifest 的严格步骤，注册中心在执行 handler 前按以下顺序检查：

1. 找到具体实现；
2. 找到实现的能力契约；
3. 找到内容绑定 manifest；
4. 比较预期 manifest digest 与实际 manifest digest；
5. 重新核对 manifest 中的输入/输出 Schema digest 与当前安装 Schema 内容；
6. 比较旧能力契约指纹；
7. 执行输入 Schema；
8. 只有以上全部通过才调用 handler；
9. handler 返回后执行输出 Schema；
10. 最后进入原有 acceptance / verifier 流程。

执行追踪新增 `manifest_status` 和 `manifest_digest`，成功步骤保存 `selected_manifest_digest`。常见状态包括：

- `verified`：manifest 与当前内容完全一致；
- `mismatch`：候选 manifest 与任务预期 manifest 不同；
- `manifest_missing`：严格步骤要求 manifest，但实现未提供；
- `schema_binding_mismatch`：manifest 本身匹配，但当前安装 Schema 内容已经漂移；
- `unavailable`：候选实现未安装；
- `unbound`：旧程序只使用实验 021 的契约指纹，没有 manifest。

## 冻结绑定审计

`benchmarks/capability-manifest-binding.json` 包含 10 个固定案例，其中 8 个是对抗样例，2 个是正向控制。

八个对抗场景覆盖：

1. 同一个输入 Schema ID，替换为不同内容；
2. 同一个输出 Schema ID，替换为不同内容；
3. 保留契约但替换抽象 `capability_id`；
4. 伪造输入 Schema digest；
5. 伪造输出 Schema digest；
6. 删除安全关键 digest 字段；
7. 增加当前版本不认识的安全语义字段；
8. 把 manifest 格式版本降级到不受支持版本。

两个正向控制用于防止“过度加固”：

- JSON 对象键顺序改变时，规范化 digest 必须保持一致；
- 具体实现注册名改变，但抽象 capability manifest 完全一致时，必须继续兼容。

冻结语料 SHA-256：

`1c08df55bc8c2b53920601ff4fcc16ea815aeead326dc29418d10f6f09e641a4`

结果：

| 边界 | 对抗样例错误放行 | 正向控制误拒绝 | 总不一致 |
| --- | ---: | ---: | ---: |
| 实验 023 的 ID-only contract | 8/8 | 0/2 | 8/10 |
| 实验 024 content-bound manifest | 0/8 | 0/2 | 0/10 |

两组都没有模型调用。

详细结果：

- `capability-manifest-binding-legacy.json`
- `capability-manifest-binding-hardened.json`

## 运行时强制实验

`benchmarks/capability-manifest-enforcement.json` 固定六个运行时场景，语料 SHA-256 为：

`37f79c98ba98b2d6df9d34bd2606d6d2ce3d1fc2bd21bcbc91304c2e7da24370`

六个场景全部符合预期：

| 场景 | 结果 |
| --- | --- |
| 不同实现名、同一合法 manifest | 正常完成 |
| 同 ID 输入 Schema 内容被替换 | handler 前拒绝 |
| 抽象 capability identity 被替换 | handler 前拒绝 |
| 严格实现缺少 manifest | handler 前拒绝 |
| 注册后内部 Schema 漂移 | handler 前拒绝 |
| fallback 中先遇到错误 manifest、后遇到合法实现 | 跳过错误实现，只执行合法实现 |

所有应拒绝场景的 handler 调用总数为 **0**。这说明 manifest 不是事后审计标签，而是真正参与执行授权。

详细结果：`capability-manifest-enforcement.json`。

## 抽象能力与具体实现分离

本实验刻意没有把 registry key 写入 manifest digest。

例如：

```text
Task requires: capability_id = tool.math

candidate 1 registry key = math.fast
candidate 2 registry key = math.portable
candidate 3 registry key = remote.math
```

只要候选实际注册的 manifest 都等于 `tool.math` 的预期 manifest，它们可以被视为同一抽象能力的不同 implementation。反之，即使两个实现拥有完全相同的旧 `CapabilityContract`，只要其 `capability_id` 或 Schema 内容不同，就不能取得该步骤的执行权。

这一步把 VDNC VM 从“比较 handler 接口字符串”向后续真正的 **capability-centric resolution** 推进了一层。

## 回归

新增 10 项单元测试，覆盖 manifest 规范化、严格格式、Schema 内容绑定、编译器自动附加、contract/manifest 一致性、替代实现、错误 capability identity、同 ID Schema 替换、注册后 Schema 漂移和 fallback 跳过错误 manifest。

全项目：**143/143 单元测试通过**。

## 结论

实验 024 支持以下安全不变量：

```text
same schema id != same executable contract

and

no matching content-bound manifest
        ↓
no capability grant
        ↓
no handler execution
```

同时，实验也证明安全绑定不要求把具体实现名称固定死：

```text
different implementation name
+ same verified abstract capability manifest
        ↓
may execute
```

这正是 Verification-Driven Neural Capability VM 后续进行自动 capability discovery / resolution 所需要的边界。

## 尚未解决的问题

024 仍然没有证明 manifest **是谁发布的**。如果攻击者可以同时替换任务中受信的预期 manifest 和本地候选 manifest，那么 SHA-256 只能证明两边内容一致，不能证明其授权来源可信。

此外，`verifier_profile` 虽然已经被 manifest digest 绑定，但它仍然只是一个标识符；运行时尚未独立解析并强制执行 profile。当前 acceptance 规则仍然是实际验证入口。

因此下一阶段不应该立刻做签名。更合理的顺序是：

1. **实验 025：Verifier Profile Execution Boundary** —— 把 `verifier_profile` 从字符串身份升级成独立的可执行验证配置，证明任务不能通过修改 acceptance 绕开 profile；
2. **实验 026：Artifact Identity Binding** —— 把模型/Adapter/WASM/ONNX 等实现制品 digest 加入 manifest；
3. **实验 027：Publisher Identity / Signature Chain** —— 为完整 manifest 建立发布者签名与信任根；
4. 然后再进入端到端 capability resolver，让应用只请求抽象能力而不是具体模型或 handler。

## 复现

一键运行：

```bash
python3 -m experiments.reproduce_experiment_024
```

分步运行：

```bash
python3 -m experiments.capability_manifest_binding \
  --mode legacy --output capability-manifest-binding-legacy.json

python3 -m experiments.capability_manifest_binding \
  --mode hardened --output capability-manifest-binding-hardened.json

python3 -m experiments.capability_manifest_enforcement \
  --output capability-manifest-enforcement.json

python3 -m unittest discover -s tests
```

全部实验均为确定性本地代码，模型调用数为 0，不使用云端 API。
