# Experiment 031 — Concurrent Acquisition Coordination / Single-Flight Download

## 问题

实验 029/030 已证明单个 acquisition 的 crash-safe persistent cache 与真实 HTTP Range/ETag 边界，但默认实现没有并发协调。真实 AI 应用可能由多个 Tab、窗口、worker 或独立进程同时请求同一模型。如果每个 requester 都先检查 cache、再各自下载，会出现重复网络流量、重复 commit，更严重时还会让一个进程的 startup recovery 把另一个仍在使用的 staging 误判为 crash orphan，或让多个 resumable writer 同时争用同一 checkpoint。

031 在实际双进程测试中确认了这个隐藏边界：030 的原始 `PersistentArtifactStore` 在并发启动时可能删除另一个活进程的 staging，使 requester 失败。因此本实验不只优化带宽，还修复 crash recovery 与 live concurrency 之间的冲突。

## 假设

对于同一 immutable artifact acquisition identity：

`artifact_id + artifact SHA-256 + size`

任一时刻最多允许一个 requester 打开 untrusted source。其他 requester 可以等待，但在获得 lease 后必须重新检查 committed cache：如果 leader 已发布合法 artifact，就直接复用；如果 leader 失败或崩溃且仍无合法 commit，follower 才接管 acquisition。

锁文件本身不是所有权。所有权来自内核 advisory `flock`；进程死亡时锁由内核释放。不同 digest/version 使用不同 key，不能被全局 mutex 或只按 artifact_id 的粗粒度锁无谓串行化。

## 实现

新增 `vdnc_vm/concurrency.py`：

- `FileAcquisitionCoordinator`：按内容身份计算 SHA-256 lock key；使用 process-local mutex + POSIX `flock`；
- `CoordinatedArtifactAcquirer`：先走 verified cache fast-path；miss 后取得 lease；在 lease 内再次 `snapshot()`；仅当仍缺失/损坏时才允许 delegate 打开 source；
- follower 等待 leader 后如果发现 committed artifact，执行 post-lock cache reuse，不再重复下载；
- leader 异常时 lease 自动释放，waiting follower 可接管；leader `os._exit(92)` 时也依赖 kernel fd close 自动释放；
- `CapabilityRegistry` 不再把缺失/损坏修复硬编码成 `force=True`，避免 follower 在 leader commit 后仍强制重下。

同时加固 `PersistentArtifactStore` recovery：031 staging token 包含与 coordination 相同的 descriptor key；recovery 在清理 staging/commit temp 前探测对应 kernel lease。如果另一个进程仍持有 acquisition lock，live workspace 不会被当成 crash residue 删除。锁文件残留但无人持锁时仍可正常恢复/接管。

## 冻结对抗集

8 个 adversarial cases：2/4 线程首次下载、2/3 进程首次下载、3 线程损坏 cache 修复、2 线程 resumable checkpoint、2 进程 resumable checkpoint、3 个并发 VM requester。无协调 baseline 要么重复 source open/commit，要么在跨进程 staging/resume 竞争中出现 requester failure。

2 个 positive controls：顺序 cache hit 不应重复 acquisition；同 `artifact_id` 但不同 digest 的两个版本必须保持独立并行，不被错误 coalesce。

## 结果

- legacy/uncoordinated：8/8 adversarial cases 违反 single-flight/并发一致性不变量；
- hardened content-keyed coordination：0/8 unsafe，0/2 false reject；
- runtime enforcement：9/9；
- 累计 HTTP requests = 12/12 expected；atomic commits = 10/10 expected；
- hard-crash leader exit = 92，waiting follower 随后接管并复用至少一个 verified resume chunk；
- 运行时累计发生 11 次 post-lock committed-cache reuse；
- 新增 12 个并发单元测试，全项目 222 tests OK；model calls = 0。

## 重要观察

031 暴露并修复了一个跨实验组合漏洞：029 的“启动时清理 orphan staging”在单进程崩溃模型下正确，但与 031 的多进程活跃 writer 组合时并不正确。安全 recovery 必须区分 **dead crash residue** 与 **live lease-protected workspace**。这说明 crash safety 与 concurrency safety 不能独立证明后简单相加，组合后需要重新验证。

## 结论边界

031 证明的是受测 macOS/Linux 风格 POSIX advisory `flock` + 本地 filesystem + localhost HTTP 场景中的单 artifact cross-thread/cross-process single-flight。它没有证明 Windows locking、NFS/SMB/分布式文件系统语义、浏览器跨 Tab Web Locks/SharedWorker、Service Worker、OPFS 锁、多机器协调、公平性、超时/取消策略或大模型并发性能。

锁文件不是 publisher identity，不参与 artifact trust。它只协调谁有资格尝试 acquisition；真正 execution authority 仍来自 Capability/Implementation Manifest、Chunk Plan、whole ArtifactDescriptor digest、atomic committed publication 与 verifier chain。
