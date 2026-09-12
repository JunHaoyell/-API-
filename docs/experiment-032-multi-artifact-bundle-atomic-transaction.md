# Experiment 032 — Multi-Artifact Bundle Atomic Transaction

## 研究问题

Experiment 026 已经让 `ImplementationManifest` 同时绑定多个 `ArtifactDescriptor`，因此“model v2 + tokenizer v1 + adapter v3 被当成同一个合法 implementation”并不是 032 才解决的问题：只要调用方预期的 Implementation Manifest 不变，单个 artifact 的 digest 不匹配就会在 loader 前失败。

032 研究的是更窄、但真实存在的缺口：**多 artifact implementation 的 acquisition 与 rollout 仍然逐 artifact 发布到 committed cache。** 如果第 N 个 artifact 下载失败，前 N-1 个新 generation artifact 已经进入 committed cache；它们虽然不能单独越过 Implementation Manifest 获得执行权，但系统缺少一个明确的“整个 implementation generation 何时作为一个整体被发布”的原子边界。

因此本实验不把 artifact cache 和 bundle publication 混为一谈：

- artifact cache 可以逐个填充并跨失败复用；
- execution-visible bundle generation 必须 all-or-nothing 发布；
- bundle publication 不能替代 artifact digest verification；
- active generation pointer 也不能单独成为 trust root。

## 设计

新增 `BundleReceipt` 与两个 publication store：

- `BundlePublicationRegistry`：默认内存原型；
- `PersistentBundlePublicationStore`：filesystem crash-safe 版本。

`BundleReceipt` 绑定：

- `bundle_id`（当前使用 implementation id）；
- `implementation_manifest_sha256`；
- 完整 artifact SHA-256 列表。

因为 Implementation Manifest digest 已经绑定 capability manifest、loader id 和全部 artifact descriptors，032 使用它作为 generation identity，不重复发明第二套模型 manifest。

Persistent publication 顺序：

1. 所有 artifact snapshot 逐个通过 026–031 的现有验证 / acquisition 链；
2. generation receipt 写 temp、`fsync(file)`、atomic replace、directory fsync；
3. active pointer 写 temp、`fsync(file)`；
4. `os.replace()` 原子切换 active generation；
5. directory fsync；
6. loader 才执行完整 snapshot tuple。

如果任意 artifact acquisition 在第 1 步失败，步骤 2–4 完全不会发生。此前已经进入 content-addressed cache 的 artifact 仍可在下一次尝试复用，但它们没有 bundle publication authority。

## Crash invariant

- crash before active-pointer replace → previous generation remains active；
- crash after active-pointer replace → new generation is active，而且它引用的 generation receipt 已先持久化；
- generation receipt 单独存在 → 不等于 active；
- active pointer receipt digest 不匹配 → inactive；
- generation receipt 被篡改 → inactive。

## Frozen adversarial boundary

`benchmarks/bundle-atomic-boundary.json` 固定 8 个 adversarial case 与 2 个 positive control。Baseline 表示 pre-032 的 per-artifact / early-pointer rollout boundary。

结果：

- legacy：8/8 违反 bundle publication invariant；
- hardened：0/8；
- positive controls：0/2 false reject。

这里的“unsafe”专指 **bundle publication atomicity violation**，不是声称 pre-032 可以绕过 026 的 exact Implementation Manifest 执行错误 artifact 组合。

## Runtime enforcement

`bundle_atomic_enforcement` 固定 9 个场景：

- 三 artifact 首次 acquisition + publish + execute；
- 后期 artifact 下载失败，loader=0；
- 已有旧 generation 时新 generation 更新失败，旧 active 保留；
- 重试复用已经缓存的新 artifact，再完成 publish；
- active pointer tamper 自愈；
- generation receipt tamper 自愈；
- `os._exit(93)` 命中 active temp fsync 后、replace 前；
- `os._exit(94)` 命中 active replace 后；
- 两 requester 同 generation 只完成一次 bundle publication，而两者都可以执行。

最终结果：9/9 场景符合预期；两个 acquisition failure 场景 loader 调用总数为 0；hard-crash exit 为 93/94。

## 当前证明了什么

032 支持以下系统不变量：

> A concrete implementation generation becomes execution-visible only after the complete ImplementationManifest-bound artifact set has verified and one atomic active-generation publication succeeds.

同时保留：

> Artifact cache population is not bundle publication authority.

这允许失败后的已验证 artifact 复用，而不需要为了“事务语义”浪费带宽重新下载所有文件。

## 没有证明什么

- Bundle Receipt / Implementation Manifest publisher signature；
- 跨所有 filesystem / 掉电模型的形式化原子性；
- Windows / network filesystem lock 与 rename 语义；
- 浏览器 OPFS/IndexedDB transaction；
- 多 GB 模型 bundle 的性能与空间回收；
- garbage collection / old-generation retention policy；
- 多进程同时更新两个不同 generation 时的生产级 rollout policy；
- capability registry / publisher identity。

因此 032 是 **content-bound multi-artifact generation publication**，不是完整的软件供应链签名系统。

## 复现

```bash
python3 -m experiments.reproduce_experiment_032
```

输出在 `reproduction-032/`。
