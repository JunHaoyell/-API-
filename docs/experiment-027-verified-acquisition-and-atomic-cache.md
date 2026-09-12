# 实验 027：Verified Acquisition and Atomic Cache Commit

## 研究问题

实验 026 已经证明：如果本地已有某个 concrete artifact，VNC-VM 可以用 Implementation Manifest + Artifact Descriptor 把实际 loader 消费的 bytes 与调用方预期内容绑定。

但 026 仍没有解决用户真正使用 AI 应用时最关键的下一步：

```text
本地没有模型 / 模型损坏
        ↓
系统去哪里拿 bytes？
        ↓
下载进行中是否会被当成已安装模型？
        ↓
下载失败是否会污染或覆盖旧 cache？
        ↓
什么时候这份 artifact 才获得“可执行”状态？
```

实验 027 研究：

> 能否把 untrusted acquisition 与 executable cache 分离，使模型/制品只有在完整 size + SHA-256 验证成功后，才通过原子 publication 从 staging 进入 committed cache；任何中断、截断、换包、混 chunk 或失败刷新都不能产生可执行的半成品？

这一步开始把 VNC-VM 从“验证本地 artifact”推进到“在用户不手动下载模型的情况下，运行时自动获得缺失 artifact”。

## 核心设计：source 不是信任根

027 新增 `vdnc_vm/acquisition.py`。

下载源只回答：

```text
“去哪里尝试取得 bytes？”
```

它不回答：

```text
“这些 bytes 是否有资格执行？”
```

执行授权仍来自实验 026 已绑定的 `ArtifactDescriptor`：

- `artifact_id`
- `role`
- `media_type`
- `size_bytes`
- `sha256`

因此 CDN、URL、mirror 或 source id 即使被重定向到另一份内容，也只能导致 acquisition 验证失败，不能通过“可信来源名称”绕过 artifact 内容身份。

`VerifiedArtifactAcquirer` 的 locator key 绑定：

```text
artifact_id + sha256 + size_bytes
```

而不是只绑定可复用的逻辑 `artifact_id`。

## 两阶段缓存状态

`ArtifactStore` 现在明确区分：

```text
staging
  ↓
完整下载
  ↓
size verification
  ↓
SHA-256 verification
  ↓
atomic publication
  ↓
committed cache
```

运行时 loader 只能通过 `snapshot()` 读取 committed cache。

`staging` 永远不被 `snapshot()` 暴露。

当前内存原型的 commit 顺序是：

1. `begin_staging(descriptor)` 创建与 descriptor 内容身份绑定的 transaction token；
2. incoming chunks 只追加到 staging；
3. 下载过程中 committed cache 不变；
4. 完成后先构造 immutable bytes；
5. 检查总大小；
6. 计算 SHA-256；
7. 与 descriptor 比较；
8. 只有验证通过才用一次 committed-state assignment 发布；
9. 验证失败则 abort staging；
10. 如果之前已有合法 committed artifact，失败刷新不会覆盖它。

因此建立当前原型的不变量：

```text
Unverified bytes
    ≠
Executable cache state
```

以及：

```text
Acquisition failure
    ↓
No new committed artifact
```

## Transparent on-demand acquisition

Artifact-backed implementation 在执行时如果：

```text
Implementation Manifest 已验证
+ Artifact Descriptor 已绑定
+ committed cache 缺失或损坏
+ 该 descriptor 有 acquisition source
```

运行时自动执行：

```text
acquire
↓
stage
↓
verify
↓
commit
↓
snapshot
↓
loader
```

调用方不需要先手动运行“下载模型”命令。

如果 committed cache 已经验证通过，则直接复用，不打开 source。

如果本地 cache 损坏而 source 可用，运行时允许从同一 descriptor 绑定 source 重新 acquisition，并用验证通过的新 bytes 原子替换损坏内容。

如果 acquisition 失败且存在另一个满足同一 Capability Manifest、并拥有自己合法 Implementation Manifest 的候选实现，则 OutcomeRouter 可以 fallback。

## 新增 machine-readable outcomes

027 增加以下 artifact acquisition 状态：

- `artifact_source_unavailable`
- `artifact_acquisition_interrupted`
- `artifact_acquisition_integrity_failed`

这些状态属于 concrete implementation 获取/加载边界，可以在存在下一合法实现时 fallback；没有可信替代实现时停止。

它们不会被当成普通模型输出验证失败。

## 冻结 acquisition 对抗审计

`benchmarks/verified-acquisition-boundary.json` 固定 10 个案例：8 个对抗场景、2 个正向控制。

八个对抗场景：

1. 下载首个 chunk 后断网；
2. 提前 EOF / 截断下载；
3. 同长度错误内容；
4. 超过声明大小的内容；
5. 两个 artifact version 的 chunk 拼接；
6. 下载中途 cache reader 探测 partial bytes；
7. 已有合法 cache 时执行失败 refresh；
8. locator/source 被重映射到错误内容。

正向控制：

1. 首次合法完整 acquisition；
2. 已有合法 committed cache 时直接命中、无需重新打开 source。

冻结 corpus SHA-256：

`d4d968cac85ba5ac995af21aa84d83877cfb89e4ed7cc1bc5cd8c4a9df3babda`

结果：

| Acquisition 边界 | 对抗场景违反安全不变量 | 正向控制误拒绝 |
| --- | ---: | ---: |
| naive：incoming chunks 直接写 executable cache | 8/8 | 0/2 |
| 027：staging + descriptor verification + atomic publication | 0/8 | 0/2 |

两组均为 0 model calls。

这里的 legacy baseline 不是“实验 026 会执行半文件”。026 的 loader 仍会在执行前重新验证 snapshot。027 对照的是一种常见但危险的 acquisition/cache 实现：**下载中的 bytes 直接写入运行时可见 cache**。本实验隔离验证的是 acquisition state machine，而不是重新声明 026 的 artifact identity 边界有缺陷。

## 运行时强制实验

`benchmarks/verified-acquisition-enforcement.json` 固定 8 个场景。

冻结 corpus SHA-256：

`a731cb9ad8bcfffed268450ff5f332ecd99e2216f1516263e1d65a25213ac7fc`

覆盖：

- 本地缺失 artifact 自动 acquisition 后执行；
- transfer 中断；
- 下载内容 hash 不匹配；
- 损坏 committed cache 从绑定 source 自愈；
- primary acquisition 失败后 fallback 到另一个已绑定实现；
- 已有合法 cache 时不触发 source open；
- 已绑定 source 在 acquisition 前消失；
- runtime acquisition 中途确认 staging 对 snapshot 不可见。

结果：**8/8 场景符合预期**。

关键运行时指标：

```text
pre-loader rejection cases: 3
loader calls in rejected cases: 0

expected acquisitions: 7
actual acquisitions:   7

expected atomic commits: 3
actual atomic commits:   3

staging entries after all cases: 0
```

这说明失败 acquisition 不会把半成品交给 loader；成功 acquisition 则在 commit 后继续沿 026 的 immutable snapshot → trusted loader 路径执行。

## 与 026 的关系

026 建立：

```text
Expected artifact identity
        ↓
Verify current local bytes
        ↓
Same immutable snapshot goes to loader
```

027 增加：

```text
Expected artifact identity
        ↓
Local artifact missing / corrupt
        ↓
Untrusted source
        ↓
Non-executable staging
        ↓
Full descriptor verification
        ↓
Atomic committed-cache publication
        ↓
026 snapshot + loader boundary
```

因此 027 不替代 026，而是在 026 前面增加 acquisition state machine。

## 当前没有证明的内容

实验 027 仍然是内存级确定性原型，不能被描述为已经完成真实大模型分发系统。

尚未实现或证明：

- HTTP range requests；
- 断点续传；
- chunk-level Merkle tree / per-chunk digest；
- OPFS / IndexedDB / filesystem 持久化；
- fsync、rename 与崩溃恢复语义；
- 多进程/多 tab 并发下载锁；
- 多 GB GGUF / ONNX / safetensors；
- mmap 后分页读取完整性；
- background prefetch；
- 带宽/电量感知下载调度；
- publisher signature / transparency log；
- Implementation Manifest 的可信来源。

当前“atomic”指**单个 artifact 在本原型 committed-cache 状态中的 publication 原子性**。Implementation Manifest 如果包含多个 artifact，它们可以分别成功缓存；只有所有必需 artifact 都获得 verified snapshot 后 loader 才执行。027 还没有提供整个多文件 implementation bundle 的 all-or-nothing commit transaction。

## 复现

```bash
python3 -m experiments.reproduce_experiment_027
```

也可以分别运行：

```bash
python3 -m experiments.verified_acquisition_boundary --mode legacy --output verified-acquisition-legacy.json
python3 -m experiments.verified_acquisition_boundary --mode hardened --output verified-acquisition-hardened.json
python3 -m experiments.verified_acquisition_enforcement --output verified-acquisition-enforcement.json
python3 -m unittest discover -s tests
```

## 下一步

实验 028 应继续研究真实分发需要的**Resumable Chunk Verification**：

```text
large artifact
↓
fixed/content-defined chunks
↓
per-chunk identity
↓
resume only verified chunks
↓
final artifact digest
↓
atomic commit
```

重点检查：断点续传时版本混合、错误 range、重复/缺失 chunk、cache poisoning，以及是否能在不重新下载整个多 GB artifact 的情况下安全恢复。

publisher identity/signature 仍应作为独立实验处理，避免把“下载可靠性”和“发布者是谁”混成一个结论。
