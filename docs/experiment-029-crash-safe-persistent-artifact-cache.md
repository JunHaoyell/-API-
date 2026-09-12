# Experiment 029 — Crash-Safe Persistent Artifact Cache

## 研究问题

Experiment 028 已证明：在一个仍驻留于 Python 内存对象的 store 中，完整且逐块验证的 chunks 可以跨 acquisition attempt 复用，最终 whole-artifact SHA-256 通过后再进入 027 的 atomic committed-cache publication。它没有证明操作系统进程突然死亡后，磁盘上的 partial/temp/checkpoint 状态仍能安全恢复。

Experiment 029 将这一层映射到真实 filesystem，并研究更严格的问题：**当进程在写 chunk、fsync、commit temp 或 atomic replace 的任意关键边界突然退出时，重启后的 VNC-VM 是否只会执行已经完整发布且仍通过 ArtifactDescriptor 的 bytes，同时能够复用可证明完整的 resume chunks。**

## 新增 PersistentArtifactStore

持久化目录被严格分离：

```text
cache-root/
├── committed/     # 唯一 loader-visible 区域
├── staging/       # 非 resumable acquisition 的 .partial 工作区
└── resume/        # content-bound verified chunk checkpoints
```

`PersistentArtifactStore.snapshot()` **只读取 `committed/`**。staging、resume、`.tmp` 文件即使包含完整模型 bytes，也不具有执行授权。

### committed publication

单 artifact 发布顺序：

```text
staging/payload.partial
        ↓ full ArtifactDescriptor.verify()
committed/.<key>.tmp.<uuid>
        ↓ write + flush + fsync(file)
os.replace(temp, final)
        ↓ fsync(committed directory)
committed/<key>.bin
```

`os.replace()` 是 loader 可见性的唯一 publication point。若在 replace 前死亡，旧 committed artifact 保持不变；若在 replace 后死亡，重启可以直接读取新 committed artifact，stale staging 会被清理。

### resume chunk durability

每个 verified chunk 也通过临时文件发布：

```text
resume/<binding>/ .chunk-N.tmp
        ↓ fsync
atomic replace
        ↓
resume/<binding>/chunk-N.bin
```

只有最终 `chunk-N.bin` 才属于可信 checkpoint。进程若在 temp fsync 后、rename 前死亡，该 temp 会在重启恢复时删除，因此 resume offset 不会前移。

resume binding 使用 descriptor identity + chunk-plan digest 的 canonical JSON，其 SHA-256 同时决定 checkpoint 目录名。重启时 binding JSON 不完整、字段异常、目录 key 不匹配或 chunk 序列有 gap，整个 checkpoint 被丢弃。

## 真正的 abrupt crash fault injection

029 不只抛 Python exception。`experiments.persistent_cache_crash_worker` 在子进程的持久化 hook 中执行：

```python
os._exit(91)
```

它绕过 `finally`、析构和正常解释器退出清理，用来模拟真实进程突然死亡。冻结运行时 corpus 包含 5 个这种硬退出场景：

- staging payload fsync 后退出；
- resume chunk temp fsync 后、rename 前退出；
- 两个 verified resume chunks 已 rename 后退出；
- commit temp fsync 后、final replace 前退出；
- final replace 后、staging cleanup 前退出。

父进程随后重新构造一个全新的 `PersistentArtifactStore` / `VerifiedArtifactAcquirer` / VM，再检查可见 cache、resume offset 与 loader 调用。

## 冻结边界攻击集

`benchmarks/persistent-cache-boundary.json` 固定 8 个对抗场景与 2 个正向控制：

1. `payload.partial` 被 naive loader 当作可执行文件；
2. fully-fsynced commit temp 被误当 publication；
3. direct overwrite 在 replace 前崩溃破坏旧 committed；
4. replace 后崩溃但独立 metadata marker 未写导致已发布 artifact 丢失；
5. orphan temp 被当成最新缓存；
6. resume chunk temp 在 rename 前被计入 offset；
7. torn resume binding 回退到旧 offset；
8. 重启后只按 size 接受被篡改 committed bytes；
9. 正常 atomic commit 跨 restart 可读；
10. 正常 verified resume 跨 restart 可继续。

弱基线模拟 direct-file + stored-offset 一类常见持久化捷径，不代表实验 028 的实现。

## 结果

冻结边界：

```text
direct-file/offset persistence
adversarial unsafe: 8 / 8
positive false reject: 0 / 2

PersistentArtifactStore
adversarial unsafe: 0 / 8
positive false reject: 0 / 2
```

同一 corpus SHA-256：

```text
7ace3430dd68cecfa3aae31c61f5b267ba3202621e732882ce3c942db3741a74
```

运行时 `benchmarks/persistent-cache-enforcement.json`：

```text
9 / 9 scenarios passed
abrupt os._exit crash points: 5 / 5
loader calls in non-execution cases: 0
verified chunks reused after process death: 2 / 2
staging leftovers after cases: 0
resume leftovers after cases: 0
model calls: 0
```

运行时 corpus SHA-256：

```text
46edd1908077d109d4a5cd4fb03642b7ee825012b8947bd5546b87bab455f3a1
```

全项目回归：

```text
Ran 200 tests
OK
```

## 现在能够证明什么

029 把 027/028 的逻辑原子性推进到了真实 filesystem state：

- `.partial`、resume、orphan temp 永不直接成为 executable artifact；
- commit temp 完整 fsync 仍不等于 publication；
- `os.replace()` 后的 final file 是单 artifact 可见性的原子边界；
- replace 前崩溃不会破坏已有合法 committed artifact；
- replace 后、cleanup 前崩溃，重启仍可直接使用已发布 artifact；
- verified resume chunks 可以跨真实进程死亡被复用；
- temp-only resume chunk 不会错误推进 offset；
- torn checkpoint binding 不被信任；
- committed bytes 在每次 snapshot 时仍重新执行 size + SHA-256，而不是“以前验证过就永远信任”。

因此当前链变为：

```text
untrusted source
→ content-bound verified chunks
→ persistent non-executable checkpoint
→ whole ArtifactDescriptor verification
→ fsynced commit temp
→ atomic replace
→ committed filesystem object
→ restart-time digest verification
→ immutable snapshot
→ trusted loader
```

## 没有证明什么

029 仍然不等于生产级跨平台模型缓存：

- 当前验证发生在本实验运行环境的普通 filesystem；不同文件系统、虚拟磁盘、网络文件系统、移动端存储的崩溃语义需要分别验证；
- `fsync` + `os.replace` 的持久性依赖 OS/filesystem 实现，029 证明的是原型在受测环境中的行为与代码不变量，不是对所有硬件掉电模型的形式化证明；
- 没有真实 HTTP `Range` / `Content-Range` / ETag；source 仍是内存 range factory；
- 没有浏览器 OPFS/IndexedDB；
- 没有跨进程/多 tab acquisition lock；
- 没有同时写入多个 artifact 的 bundle transaction；
- 没有 publisher signature / trust root；
- 没有 Merkle proof；
- 没有 2–8 GB GGUF/ONNX/safetensors 性能数据、mmap 或增量 whole-file hashing；
- 没有模拟机器突然断电、磁盘 write-cache 丢失或 bit-rot beyond later digest detection。

尤其要区分：029 的 crash safety 解决的是**“已授权 artifact 如何安全落盘和恢复”**，并没有回答“谁有权发布这个 ArtifactDescriptor/Chunk Plan”。发布者身份仍应由后续签名链实验解决。

## 下一步

下一阶段优先从本地文件系统扩展到真实网络语义：

**Experiment 030 — HTTP Range / ETag Content-Identity Enforcement**

目标包括：

- 真正的 HTTP Range 请求；
- 强制检查 206 / `Content-Range`；
- ETag/Last-Modified 不能替代 artifact digest，但可用于版本漂移与 resume 前置检测；
- mirror/CDN redirect 不获得信任权；
- source 在 resume 中间改变 ETag/content 时不能与旧 chunks 混合；
- 服务器返回 200 忽略 Range、错误 offset、gzip/content-encoding 改写、短读/超读时安全失败；
- 保留 029 persistent checkpoint 与 027 atomic commit。

之后再分别研究浏览器 OPFS、多进程锁、多文件 bundle transaction、publisher signature 与真实大模型性能。

> 后续状态：多进程 acquisition 协调已在 Experiment 031 通过 content-keyed POSIX `flock` + lock-internal cache recheck 实验覆盖，并发现/修复了 029 startup recovery 与 live writer 并发组合时的 staging 清理冲突；029 原始单进程结论本身不变。

## 复现

```bash
python3 -m experiments.reproduce_experiment_029
```
