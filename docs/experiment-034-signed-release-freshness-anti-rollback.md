# Experiment 034 — Signed Release Freshness / Anti-Rollback

## 研究问题

Experiment 033 证明了受信 publisher 对精确 Capability Manifest 与 Implementation Manifest digest 的授权，但数字签名只证明“这个对象曾被授权”，不证明“它仍是允许执行的最新 release”。因此一个 CDN、mirror、离线缓存或攻击者可以回放历史上合法签名的旧 implementation，只要旧 key 仍受信，033 的签名检查仍会通过。

034 的问题是：**在不牺牲离线运行、key rotation、crash-safe bundle publication 与 capability fallback 的前提下，能否把历史合法但已低于本地安全 floor 的 release 在 loader 前拒绝？**

## 新边界

新增 `SignedReleaseEnvelope`，Ed25519 签名 payload 使用独立 domain `vdnc.publisher-release/v1`，绑定：

- `publisher_id`
- `key_id`
- stable `release_scope`
- `implementation_id`
- monotonic `release_epoch`
- `capability_manifest_sha256`
- `implementation_manifest_sha256`

普通 Manifest signature 继续回答 **who authorized this exact object**；Release Envelope 回答 **which monotonic release epoch this exact object belongs to**。两者不能互相替代。

运行时为每个 `(publisher_id, release_scope)` 维护 `ReleaseFloor`。规则为：

- `incoming_epoch < floor` → `publisher_release_rollback`
- `incoming_epoch == floor` 且 implementation digest 不同 → `publisher_release_equivocation`
- 相同 epoch + 相同 digest → 可重复离线执行
- 更高 epoch → 只有完整 bundle 已安全 active 后才推进 floor

Key rotation 不重置 floor；floor 属于 publisher namespace + release scope，而不是某一把 key。

## 为什么不能“看到高版本就立刻抬高 floor”

如果仅仅收到一个合法签名的 epoch 6 manifest 就把 floor 从 5 提升到 6，而 epoch 6 的模型随后下载失败，客户端会同时拒绝仍然完整可用的 epoch 5，形成由合法未来元数据触发的持久 DoS。

因此 034 只在完整 artifact snapshots 已验证且 bundle generation 即将/已经发布时进入 freshness transaction。

## Crash-safe freshness transaction

持久化路径新增：

```text
freshness/
  pending/
  floors/
```

发布顺序：

```text
verify publisher chain
→ verify signed release envelope
→ check monotonic floor
→ verify/acquire all artifacts
→ fsync pending release record
→ atomically publish bundle active generation
→ atomically publish new release floor
→ remove pending record
→ loader
```

如果进程在 bundle active pointer 已替换、floor 尚未来得及写入时硬退出，重启 recovery 会读取 pending record，并比较当前 active generation 的 Implementation Manifest digest：

- active generation == pending digest → finalize floor
- active generation 未切换 → discard pending，不抬高 floor

因此既关闭了“新 generation 已 active、旧 floor 仍允许 rollback”的 crash window，也避免失败下载提前封死当前版本。

## 冻结对抗集

8 个 adversarial cases：

1. floor=5 后回放 epoch 1
2. floor=5 后回放 epoch 4
3. key rotation 后仍用旧 trusted key 回放 epoch 3
4. 用新 trusted key 签一个低于 floor 的 epoch 4
5. 同 epoch 5 绑定另一个 implementation digest
6. 把 signed release 放到另一个 release scope
7. 签名后篡改 release epoch
8. 持久化 floor 被撕裂/损坏时尝试 fail-open

2 个 positive controls：当前 epoch + 当前 digest 重放，以及合法更高 release。

结果：Experiment 033 的 signature-only boundary 为 8/8 unsafe；034 为 0/8 unsafe，0/2 false rejects。

## Runtime enforcement

9 个 runtime cases 覆盖：首次 release、升级、rollback、same-epoch equivocation、key rotation、旧 key replay、offline cached current release、未来 release acquisition 失败、以及 bundle pointer 切换后的真实 `os._exit(95)`。

结果：9/9 passed；所有目标 non-execution attempts 的 loader calls 为 0。硬退出后持久化 floor 从 epoch 1 自动恢复到 epoch 5，随后旧 epoch 1 在 loader 前被拒绝。合法 epoch 6 acquisition 失败不会把 floor 从 5 抬高，epoch 5 仍可执行。

## 没有证明的内容

034 **不**声称客户端知道“全球最新版本”。它证明的是：**一旦某个更高 release 已被本客户端安全接受，该 release scope 不能再执行更低版本。** 离线设备在从未见过新版本时仍可能运行自己当前最高 floor，这是离线可用性与全局 freshness 之间的必然边界。

034 也没有解决：

- publisher transparency log / global consistency
- trusted time / key expiry
- delegated publishers
- remote attestation
- malicious local administrator 回滚整个 VM 数据目录/磁盘快照
- browser secure storage / hardware monotonic counter

本地恶意管理员如果能把整个持久化状态连同 cache 一起恢复到旧磁盘快照，纯软件 floor 无法提供硬件级 anti-rollback。那需要 TPM/Secure Enclave/OS keystore monotonic state 或远程 transparency/freshness service，属于另一威胁模型。
