# Experiment 028 — Resumable Chunk Verification

## 研究问题

Experiment 027 证明了缺失 artifact 可以从不可信 source 获取，先进入不可执行 staging，只有整份 size + SHA-256 验证通过后才原子发布到 committed cache。但 027 的失败语义是“中断就丢弃本次 staging，下次从 0 重新获取”。对数 GB 模型，这会让一次 70%–90% 的网络中断造成近乎整份重传。

Experiment 028 研究更严格的问题：**如何允许下载中断后复用已经取得的字节，同时不把“记住 offset”变成新的完整性绕过面。**

目标不是证明 HTTP 下载性能，而是固定一个续传安全边界：只有完整、逐块通过绑定 digest 的 chunk 可以跨 acquisition attempt 保留；任何 partial tail、本地 checkpoint 损坏、source 版本漂移或错误 Range 响应都不能进入最终可执行 cache。

## 设计

新增 `ArtifactChunkPlan`：

- `artifact_id`
- `artifact_sha256`
- `artifact_size_bytes`
- `chunk_size`
- 每个固定 chunk 的 SHA-256
- chunk-plan canonical digest

Chunk Plan 必须与最终 `ArtifactDescriptor` 的逻辑 id、整文件 SHA-256 和 size 一致。它提供**续传期间的局部完整性判断**，但不取代 Experiment 026 的最终 whole-artifact identity。

新增 resume checkpoint 区域：

```text
untrusted source
      ↓ range(offset)
transport pieces
      ↓ re-chunk to fixed plan boundary
per-chunk SHA-256
      ↓ only verified complete chunks survive
resume checkpoint (non-executable)
      ↓ all chunks received
whole-artifact size + SHA-256
      ↓
Experiment 027 staging
      ↓ atomic commit
committed executable cache
      ↓
verified snapshot → loader
```

关键不变量：

1. partial chunk 永不进入持久 resume checkpoint；
2. 新 attempt 开始时，所有已保存 chunk 会重新计算 digest；
3. resume key 同时绑定 artifact content identity 和 chunk-plan digest；
4. Range 从“已验证完整 chunk 的总长度”开始，而不是任意网络 offset；
5. resumed source 的第一个错误 chunk 立即失败并清空 checkpoint；
6. 即使所有 chunk digest 都通过，最终仍必须重新验证 whole-artifact SHA-256；
7. resume checkpoint 对 artifact loader 不可见；
8. 只有 Experiment 027 的 atomic committed cache 能产生 executable snapshot。

## 为什么仅保存 offset 不够

`bytes_downloaded = 1.7 GB` 只能说明“以前写过这么多字节”，不能说明这些字节仍然是：

- 同一个模型版本；
- 同一个 artifact descriptor；
- 未被本地存储修改；
- 与新的 Range response 属于同一内容。

因此 028 的 resume unit 不是任意 byte prefix，而是**完整且逐块验证的 fixed chunk**。

## 冻结对抗集

`benchmarks/resumable-chunk-boundary.json` 固定 8 个对抗场景和 2 个正向控制：

1. 中断发生在完整 chunk + partial tail 后；
2. 本地 checkpoint chunk 被修改；
3. 两次 acquisition 之间 source 换版本；
4. 同长度不同版本 chunk splice；
5. source 忽略 Range offset，从 byte 0 重新发送；
6. 相同 `artifact_id` 的新 descriptor 错误复用旧 checkpoint；
7. 旧 Chunk Plan 被用于另一个 artifact descriptor；
8. 恶意/错误 Chunk Plan 的每个 chunk 都通过，但 whole artifact 与授权 descriptor 不符；
9. 合法中断后续传；
10. 合法首次完整 acquisition。

弱基线是常见的 `artifact_id + byte offset + arbitrary persisted prefix` 续传方式。它不是 Experiment 027 的实现；它用于说明如果把 027 直接扩展成“保存 staging 长度后继续”，会新增哪些安全失败。

## 结果

冻结边界结果：

```text
byte-offset-only resume
adversarial unsafe: 8 / 8
positive false reject: 0 / 2

chunk-bound verified resume
adversarial unsafe: 0 / 8
positive false reject: 0 / 2
```

两组使用相同 corpus，SHA-256：

```text
6c539793b89e5ace61866b8fa3ddc23eca5523936f9d29f31d179c4e228b6ec6
```

运行时冻结集 `benchmarks/resumable-chunk-enforcement.json`：

```text
9 / 9 scenarios passed
loader calls in non-execution cases: 0
verified chunks expected to be reused: 9
verified chunks actually reused: 9
untrusted resume-state resets expected: 4
untrusted resume-state resets actual: 4
resume leftovers after completed/rejected scenarios: 0
model calls: 0
```

运行时 corpus SHA-256：

```text
a633dbbc2c5ae6faa5aa1eec5b243a6c6b598f35c94ab6d070c570f5f7db3f27
```

全项目回归：

```text
Ran 190 tests
OK
```

## 新证明的行为

### 中断只保留完整验证 chunk

例如固定 chunk 为 8 bytes，source 在 19 bytes 后断开：

```text
received: 19 bytes
verified checkpoint: 16 bytes
unverified tail: 3 bytes discarded
```

下一次请求从 byte 16 开始，而不是 byte 19。

### acquirer 重建后仍可续传

实验会销毁第一个 `VerifiedArtifactAcquirer`，保留 store checkpoint，然后创建新的 acquirer。第二个对象重新检查已有 chunks 后从验证边界继续。它证明 resume state 不依赖旧 acquirer 对象的内存计数器。

这仍不是“真实进程崩溃恢复”；当前 `ArtifactStore` 本身仍是内存对象。

### source 换版本不能与旧前缀拼接

旧前缀通过原 Chunk Plan 后保留；第二次 Range 返回另一版本 bytes。第一个不匹配的固定 chunk 被拒绝，resume checkpoint 清空，committed cache 不产生新 artifact，loader 调用为 0。

### 错误 Range response 被立即发现

如果客户端请求 `Range: bytes=8-`，但 source 从 byte 0 返回，返回的第一个 block 会被拿来与 plan 的 chunk 1 digest 比较并失败，而不是盲目 append。

### 最终 whole-artifact digest 仍是最高完整性门

028 明确加入“恶意 Chunk Plan”测试：构造一个 plan，其 chunk hashes 全部描述错误 payload，但 metadata 假装绑定目标 artifact。逐块检查可以全部通过；最终 `ArtifactDescriptor.verify()` 仍会因为整文件 SHA-256 不同而拒绝，并清空 resume state。

因此当前执行授权仍保持：

```text
chunk verification success
        ≠ executable authority

whole ArtifactDescriptor success
+ Experiment 027 atomic commit
        = loader-visible artifact
```

## 与 027 的关系

028 没有替换 027 的 atomic publication，而是在它前面增加可恢复传输层：

```text
027:
source → ephemeral staging → whole verify → atomic commit

028:
source → verified resumable chunks → whole verify
       → 027 staging → atomic commit
```

这样“节省重传”不会把 partial state 暴露给 loader。

## 当前没有证明什么

Experiment 028 仍然不是生产级大模型分发实现：

- source 仍是内存 random-access factory，不是真实 HTTP `Range` / CDN；
- resume checkpoint 仍在 Python `ArtifactStore` 内存中，没有 filesystem/OPFS/IndexedDB 持久化与 fsync；
- “重建 acquirer”不等于操作系统进程崩溃后恢复；
- Chunk Plan 当前由受信任测试/运行时配置提供，尚未通过 publisher signature 或 Implementation Manifest 签名链认证；
- 没有 Merkle tree/proof；当前是线性 chunk hash list；
- 没有验证 ETag、HTTP `Content-Range`、TLS、mirror metadata；
- 没有并发 acquisition、跨 tab/process lock；
- 没有多文件 model bundle 的 all-or-nothing commit；
- 没有真实 GGUF/ONNX/safetensors/MLC bundle；
- 没有测量 2–8 GB 模型的性能、hash CPU 成本或 checkpoint metadata 体积。

尤其要区分：028 的 final artifact SHA-256 可以阻止错误 bytes 获得执行权，但 **Chunk Plan 本身的发布者身份仍未证明**。伪造 plan 在当前设计下不能绕过最终 artifact digest，但可以制造下载失败/DoS 或降低续传效率。Publisher identity 应作为独立后续实验处理。

## 下一步

下一阶段优先进入真实持久层而不是继续扩大内存状态机：

**Experiment 029 — Crash-Safe Persistent Artifact Cache**

目标：将 committed cache、resume checkpoint 和 atomic publication 映射到真实 filesystem semantics，并通过 kill/restart fault injection 验证：

- chunk 写入中崩溃；
- checkpoint metadata 写入中崩溃；
- whole verify 后、rename 前崩溃；
- rename 后、metadata 更新前崩溃；
- 旧 committed artifact 在失败更新期间仍可用；
- 重启后只恢复可证明完整的 resume chunks；
- `.partial` / temp 文件永不被 loader 当作 executable artifact。

随后再分别研究真实 HTTP Range/ETag、浏览器 OPFS、多文件 bundle transaction 和 publisher signature。

## 复现

```bash
python3 -m experiments.reproduce_experiment_028
```
