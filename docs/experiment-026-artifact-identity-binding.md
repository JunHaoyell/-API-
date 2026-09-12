# 实验 026：Artifact Identity Binding

## 研究问题

实验 021–025 已经逐步绑定并强制执行：

- Capability Contract；
- 输入/输出 Schema 内容；
- Capability Manifest；
- Verifier Profile 语义与实际验证入口。

但到实验 025 为止，运行时仍存在一个重要断层：

```text
Capability 正确
+ Schema 正确
+ Verifier 正确
+ Manifest 正确

并不能推出

真正被执行的 model / adapter / ONNX / WASM 字节正确
```

如果本地缓存中的模型文件被替换，025 的边界仍可能继续看到同一个 capability implementation 名称并执行它。

实验 026 研究：

> 能否把一个具体 implementation 与其实际 artifact 内容身份绑定，并保证只有当前安装字节与调用方预期 Implementation Manifest 完全一致时，trusted loader 才获得执行机会？

同时必须保留实验 024 的重要性质：**抽象 capability 不能被具体模型身份锁死**。不同实现、不同 artifact 仍应能够满足同一个 Capability Manifest。

## 两层 Manifest，而不是把模型 Hash 塞进 Capability Manifest

本实验没有修改 Capability Manifest v2 的抽象职责。

Capability Manifest 继续回答：

```text
“这个能力是什么？”
```

例如：

```text
tool.math
+ contract
+ input/output schema digests
+ verifier profile digest
```

新增 `ImplementationManifest` 回答：

```text
“这个具体实现到底由什么构成？”
```

当前格式：

```json
{
  "implementation_manifest_version": "1",
  "implementation_id": "candidate",
  "capability_manifest_sha256": "sha256:...",
  "loader_id": "vdnc.json-output/v1",
  "artifacts": [
    {
      "descriptor_version": "1",
      "artifact_id": "artifact:candidate",
      "role": "program",
      "media_type": "application/vnd.vdnc.executable+json",
      "sha256": "sha256:...",
      "size_bytes": 54
    }
  ]
}
```

因此形成两级绑定：

```text
Application / Task
        ↓
Capability Manifest
“需要什么抽象能力”
        ↓
Implementation Manifest
“当前候选如何实现这个能力”
        ↓
Artifact Descriptor(s)
“loader 被允许消费哪些确切字节”
```

这避免了下面的错误设计：

```text
Capability Manifest
直接绑定 model.gguf hash
        ↓
能力 == 某一个模型
        ↓
fallback / device-specific implementation 被锁死
```

026 保留的是：

```text
同一 Capability Manifest
        ↓
implementation A + artifact A
implementation B + artifact B
implementation C + artifact C
```

每个 implementation 有自己的 content-bound Implementation Manifest。

## Artifact Descriptor

新增 `vdnc_vm/artifacts.py`。

每个 artifact descriptor 绑定：

- `artifact_id`
- `role`
- `media_type`
- `sha256`
- `size_bytes`
- descriptor version

这里同时校验 size 与 SHA-256。size 不是密码学证明，但可以更早识别截断下载，并使 descriptor 对缓存状态有更明确的约束。

`role` 与 `media_type` 也进入 Implementation Manifest digest，因为“相同字节作为 model、adapter 或其他输入交给不同加载语义”不能默认视为同一 implementation。

## Verify-then-execute snapshot

本实验刻意避免一个简单 TOCTOU 问题：

```text
验证 artifact A
↓
重新读取路径
↓
实际执行 artifact B
```

`ArtifactStore.snapshot()` 的顺序是：

1. 取得当前已安装 bytes；
2. 检查 `size_bytes`；
3. 计算 SHA-256；
4. 与 descriptor 比较；
5. 返回不可变 `ArtifactSnapshot`；
6. trusted loader 直接消费这一个 snapshot。

因此在当前内存原型中：

> 通过 digest 检查的 bytes 与 loader 实际读取的 bytes 是同一份不可变 byte string。

这不等价于已经解决真实多 GB 模型文件的 mmap、分页或操作系统级竞态。那需要后续专门的文件 acquisition / cache 实验。

## Trusted Artifact Loader

新增 `ArtifactLoaderRegistry`。

026 使用 `vdnc.json-output/v1` 作为确定性实验 loader。它不是为了模拟模型质量，而是为了让实验可以严格证明：**输出确实由刚刚通过 hash 验证的 artifact snapshot 决定**。

实验 artifact：

```json
{
  "program_version": "vdnc.json-output/v1",
  "output": "2"
}
```

loader 不读取另一个 handler 或另一个文件。它只读取已验证 snapshot。

因此 026 可以在零模型调用、无生成随机性的情况下隔离测试 artifact execution authority。

当前 loader registry 属于 VDNC VM 的 trusted computing base。026 绑定 `loader_id`，但**没有对 loader Python 代码本身做二进制 hash、签名或 remote attestation**。如果攻击者已经可以在同一个 trusted `loader_id` 下任意替换 VM loader 代码，本实验不声称可以检测。这属于后续 runtime/TCB integrity 问题。

## 运行时授权顺序

Artifact-backed implementation 的严格路径现在是：

```text
candidate implementation exists
        ↓
expected Implementation Manifest exists
        ↓
actual implementation manifest digest matches
        ↓
implementation → Capability Manifest binding matches
        ↓
trusted loader id exists
        ↓
all artifact ids exist locally
        ↓
size matches
        ↓
SHA-256 matches
        ↓
immutable artifact snapshot created
        ↓
Capability Manifest / Schema / Verifier preflight
        ↓
input Schema
        ↓
trusted loader consumes verified snapshot
        ↓
output Schema
        ↓
bound verifier profile executes
        ↓
verified result may be granted
```

对于 artifact-backed implementation，如果任务根本没有提供预期 `ImplementationManifest`：

```text
implementation_manifest_required
→ stop
```

这个状态不能通过 fallback 绕过，因为这代表调用方没有建立具体 implementation 的授权基准。

如果调用方已经绑定了候选，但某一候选本地 artifact 损坏或缺失：

```text
artifact_integrity_failed / artifact_unavailable
        ↓
可以 fallback 到另一个同 Capability Manifest、且自己有合法 Implementation Manifest 的实现
```

这样既 fail closed，又保留 implementation substitutability。

## 冻结对抗审计

`benchmarks/artifact-identity-binding.json` 固定 10 个案例：8 个对抗样例、2 个正向控制。

八个对抗场景：

1. 同 `artifact_id`、同长度，但替换实际 bytes；
2. artifact 被截断；
3. artifact 被替换后，同时重写本地 descriptor digest；
4. artifact role 被替换；
5. media type 被替换；
6. loader id 被替换；
7. implementation 被重新绑定到另一个 Capability Manifest；
8. 在 implementation 中额外注入一个未授权 adapter artifact。

正向控制：

1. 完全一致的 primary implementation；
2. 另一个 implementation id、另一个 artifact，但满足同一个抽象 Capability Manifest。

冻结语料 SHA-256：

`c8f0ab7a45ca72e7eb01007d4542ee921fcca0215527806299b3298f93f1e787`

结果：

| 边界 | 对抗样例错误放行 | 正向控制误拒绝 | 总不一致 |
| --- | ---: | ---: | ---: |
| 实验 025：只验证抽象 capability，具体 artifact 未绑定 | 8/8 | 0/2 | 8/10 |
| 实验 026：Implementation Manifest + artifact bytes | 0/8 | 0/2 | 0/10 |

两组模型调用均为 0。

这个对照的含义不是“025 有 bug”，而是威胁模型向下延伸了一层：025 的研究对象到 verifier 为止，本来就没有 concrete artifact identity。

## 运行时强制实验

`benchmarks/artifact-identity-enforcement.json` 固定 7 个运行时场景。

冻结语料 SHA-256：

`b5bde6727e293e8f8d53bec8eeb7153f2d4a44fdce74e0507d4ec3c58abde70d`

结果：**7/7 符合预期**。

覆盖：

- 合法 verified artifact 实际执行；
- bytes 篡改；
- artifact 缺失；
- Implementation Manifest descriptor 替换；
- trusted loader 被移除；
- 调用方未绑定 Implementation Manifest；
- primary artifact 损坏后 fallback 到另一个合法 implementation。

其中 5 个应在 artifact loader 前停止的场景：

```text
实际 artifact loader calls = 0
```

需要真实消费 verified snapshot 的两个场景：

```text
预期 loader calls = 2
实际 loader calls = 2
```

合法 artifact 输出 `7` 的场景最终输出确实为 `7`，而不是某个与 artifact 无关的预注册 handler 结果。这用于证明当前原型中的 verify-to-use linkage。

## Fallback 性质

本实验专门保留一个不同 artifact 的 alternate implementation：

```text
primary
  artifact A
  ↓ corrupted
  reject before loader

alternate
  artifact B
  ↓ verified
  loader executes
  ↓
complete
```

结果：

- primary 的损坏 artifact 未执行；
- alternate 成功执行；
- 总 loader 调用只有 1 次；
- 最终 selected capability 为 alternate。

因此：

> Concrete artifact binding does not require model lock-in at the abstract capability layer.

## 当前示例摘要

实验中 `candidate` 的示例 Implementation Manifest digest：

`sha256:3574f633e569690ae2a6e2cae972828f5e15b9d60484d65d1868e459954d1a5e`

示例 artifact digest：

`sha256:72930fd4b7f7cfb823dff9f95c867796335e13e4eea1f71f16cbf405fb5af891`

对应 Capability Manifest v2 digest 仍为：

`sha256:61c2d31500cdb4b177b308f11e41061f20fcc2f157f9434ea1ae17a3a6641489`

注意：Implementation Manifest digest 包含 implementation id、loader id、Capability Manifest digest 和 artifact descriptors；不同合法 implementation 应该拥有不同 Implementation Manifest digest。

## 回归

新增 10 项 artifact / implementation 单元测试。

全项目：**165/165 单元测试通过**。

新增测试覆盖：

- Artifact Descriptor 内容 hash；
- strict descriptor parsing；
- 多 artifact 顺序规范化；
- duplicate artifact id 拒绝；
- verified snapshot 真实驱动执行；
- bytes 篡改 pre-loader rejection；
- artifact 缺失；
- 同 implementation id descriptor 替换；
- artifact-backed implementation 必须有调用方预期 manifest；
- 损坏 primary → verified alternate fallback。

## 本实验支持的安全不变量

实验 026 支持：

```text
abstract capability authorization
!=
concrete implementation authorization
```

以及：

```text
no matching Implementation Manifest
OR implementation-to-capability binding mismatch
OR artifact unavailable
OR artifact bytes do not match descriptor
OR trusted loader unavailable
        ↓
no artifact loader execution
```

对于成功路径：

```text
verified artifact snapshot
        ↓
that exact snapshot is consumed by the loader
        ↓
output still must pass Schema + bound verifier
        ↓
capability result may be granted
```

这把 VNC-VM 的执行授权链推进为：

```text
Capability Contract
+ Schema identity
+ Capability Manifest
+ Verifier Profile
+ Implementation Manifest
+ Artifact byte identity
        ↓
execution authority
```

## 尚未解决的问题

> 历史说明：下面是实验 026 冻结时的边界。实验 027 已经实现最小内存版 staging + verified atomic commit，但 HTTP/断点续传/真实持久化等仍未解决。

026 仍没有解决：

1. **发布者身份与签名。** SHA-256 证明“是不是预期内容”，不证明“谁发布或授权了这些内容”。
2. **网络获取与原子缓存。** 当前 `ArtifactStore` 是内存实验缓存，还没有 HTTP/CDN 分块获取、断点续传、staging、校验后原子 commit。
3. **真实大模型文件。** 实验 loader 使用很小的 JSON executable artifact；尚未对 GGUF、ONNX、safetensors、MLC bundle 或 adapter 做真实加载实验。
4. **大文件 verify-to-use。** 当前不可变 bytes snapshot 很适合证明语义，但多 GB 模型不能简单整份复制到 RAM。真实系统需要安全的文件句柄、mmap、chunk hash 或 Merkle verification 设计。
5. **Trusted loader / VM binary identity。** loader id 被绑定，但 loader 代码本身仍属于本地 TCB。
6. **Manifest 来源信任。** 任务里的预期 Implementation Manifest 当前假设来自可信编译器/解析器；还没有签名 registry 或透明日志。
7. **版本回滚 / revoke。** 尚未实现最低安全版本、撤销列表或 publisher key rotation。

因此，026 证明的是一个明确但有限的性质：

> 如果调用方已经拥有一个可信的 expected Implementation Manifest，当前 VM 可以阻止本地 concrete artifact 被静默替换，并确保 trusted loader 消费的是通过内容验证的那份 bytes。

它还不是完整软件供应链安全系统。

## 下一步

最贴近本项目“用户无感获取模型”的下一项实验是：

**实验 027：Verified Acquisition and Atomic Cache Commit**

目标：

```text
resolver 得到 expected Implementation Manifest
        ↓
artifact 本地不存在
        ↓
后台获取到 staging area
        ↓
分块/完整性校验
        ↓
只有全部 descriptor 验证通过才 atomic commit
        ↓
运行时可见
```

重点攻击包括：

- 下载中断留下半文件；
- 同 URL 内容被替换；
- resume 后拼接不同版本 chunks；
- 校验失败但错误进入可执行缓存；
- 并发 reader 看见未验证 staging 内容；
- cache key 与 artifact identity 混淆。

发布者签名和 provenance 应作为再下一层独立实验，因为“安全获取预期 bytes”和“预期 manifest 是否来自可信发布者”是两个不同命题。

## 复现

一键运行：

```bash
python3 -m experiments.reproduce_experiment_026
```

分步：

```bash
python3 -m experiments.artifact_identity_binding \
  --mode legacy --output artifact-identity-legacy.json

python3 -m experiments.artifact_identity_binding \
  --mode hardened --output artifact-identity-hardened.json

python3 -m experiments.artifact_identity_enforcement \
  --output artifact-identity-enforcement.json

python3 -m unittest discover -s tests
```
