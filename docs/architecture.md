# VDNC VM 技术架构

## 核心假设

一个受限设备上的小模型，如果获得结构化任务、按需能力、确定性工具和局部验证，在边界明确的任务中可以用更低峰值内存达到接近较大模型的任务完成率。

这不是“让小模型在所有问题上变成大模型”。系统必须能识别能力边界，并在预算耗尽时停止或升级。

## 系统边界

### 控制层

控制层把自然语言转换为任务字节码，并负责：

- 提取目标、限制和输出格式；
- 生成带依赖关系的任务图；
- 为每一步提前生成验收规则；
- 估计难度、风险和推理预算；
- 根据失败类型选择重新规划、重新执行或更换能力。

### 能力层

能力是具有输入契约和输出契约的可寻址模块。能力可以由本地模型提示模板、Adapter、检索索引或确定性工具实现。

第一阶段只允许声明式能力，不执行上传者提供的任意代码。能力包必须声明：

- 唯一标识与不可变版本；
- 兼容的基础模型；
- 所需权限；
- 内存和加速器要求；
- 输入输出契约；
- 验证方法；
- 许可证和内容哈希。

### 执行层

执行层按照 DAG 顺序运行。当前原型采用串行调度，保证依赖语义和可重复性。后续只有在共享状态、显存预算和依赖允许时，才合并或批量执行独立步骤。

每个步骤具有独立的尝试预算。验证失败时，反馈只返回当前步骤；已经通过的依赖结果保持不变。

步骤之间传递的是证据包，而不是孤立文本。证据包包含原始输入、执行能力、契约指纹、输入输出 Schema 状态、输出、验收规则、验证状态和尝试次数。后续模型可以区分“模型生成的说法”和“已经由确定性工具验证的事实”。

### 验证层

验证顺序固定为：

1. 类型、格式和 Schema；
2. 程序测试、计算和业务规则；
3. 引用与来源检查；
4. 独立模型判断；
5. 必要时升级能力。

模型判断不能覆盖确定性验证结果。

当前证据约束验证器还会检查输出中的数字是否来自已经验证的依赖证据，并支持必需内容和最大句数。这是可自动判定的“语义边界”，用于阻止模型加入看似合理但没有依据的数字。更一般的事实蕴含判断仍需要独立验证模型或领域规则。

## 任务字节码原则

任务字节码是声明式数据，不是任意可执行代码。它必须满足：

- 可序列化；
- 可静态检查；
- 可追踪到原始用户要求；
- 每一步输出可单独验证；
- 重试次数和资源预算有上限；
- 能力权限默认关闭并显式声明。

## 当前实现

当前代码验证了最小执行语义：

- 通过本地模型把自然语言编译成任务字节码；
- 对无效编译结果提供反馈并有限重试；
- 限制任务步数、能力白名单、能力输入契约和模型步骤验收规则；
- 确认所有步骤都能通过依赖关系通向用户最终结果；
- 加载和检查 JSON 任务程序；
- 检测缺失依赖和循环依赖；
- 根据依赖顺序执行步骤；
- 通过注册中心调用能力；
- 在调用前核对能力契约指纹和内容绑定 Capability Manifest；
- Capability Manifest v2 将抽象 capability identity、契约、输入/输出 Schema SHA-256 与 verifier profile SHA-256 绑定，并允许不同实现名满足同一个抽象能力；
- Implementation Manifest v1 独立绑定 concrete implementation、Capability Manifest digest、trusted loader id 与 artifact descriptors，不把具体模型身份塞进抽象 capability；
- Artifact Descriptor 绑定 role、media type、size 与 SHA-256；artifact-backed 实现只有在当前 bytes 与调用方预期 manifest 一致时才生成不可变 snapshot 交给 loader；
- Verified acquisition 把 untrusted source 与 executable cache 分离：incoming chunks 进入 staging，只有完整 size/SHA-256 验证后才原子发布到 committed cache；失败 acquisition 不覆盖已有合法 commit，已验证 cache 命中不重新打开 source；
- 在 handler 前重新核对当前安装 Schema 与 verifier profile 内容，并强制检查 acceptance 是否满足绑定 profile 的最低政策，再执行输入 Schema；
- 在 handler 返回后先执行输出 Schema，再由绑定 verifier profile 的 normalizer + rule engine 执行验收；
- 向模型修复请求提供具体失败原因；
- 验证通过后才允许后继步骤使用结果；
- 重试耗尽后明确失败。

当前已经实现独立 verifier profile 执行、Capability Manifest 内容绑定、concrete implementation / artifact byte identity、verified acquisition、content-bound resume，以及 filesystem-backed `PersistentArtifactStore`。实验 029 用 write/fsync + atomic replace + restart revalidation 和子进程硬退出验证单 artifact crash-safe publication/recovery；loader 只读取 committed 区。实验 030 已加入基于 Python 标准库与 localhost HTTP/1.1 server 的真实 Range/ETag/Content-Range 传输边界；实验 031 已加入 content-keyed POSIX `flock` single-flight，并修复 startup recovery 误删 live staging 的组合并发漏洞。尚未覆盖浏览器 Fetch/Service Worker/Web Locks、HTTP/2/3、TLS/CDN、OPFS、Windows/网络文件系统锁语义、大模型 mmap。实验 033 已实现 Capability/Implementation Manifest 的 Ed25519 publisher 签名链与显式 trust/revocation store；实验 034 进一步加入 signed release epoch、持久化 monotonic rollback floor 与 crash-safe pending recovery。仍未实现 delegated publisher、Adapter 热加载、并行调度和云端升级。现有 publisher/release chain 证明受信发布者授权了精确 manifest digest，并阻止本客户端已经接受过的 release scope 回退到较低 epoch，但仍不能证明全球最新版本，也不能证明 trusted loader / rule engine 二进制本身的 code-signing identity。

## 建议演进顺序

1. 建立自然语言编译基准，验证要求召回率和契约一致性。
2. 扩展现有受限 Schema 方言，并增加代码测试和引用验证器。
3. 建立任务轨迹格式，记录每次决策的成本和结果。
4. 训练难度分类器和停止策略。
5. 已实现 verified acquisition 的最小内存原型：staging、完整 artifact 校验、失败不提交、原子 committed-cache 可见性。
6. 扩展为 resumable chunk verification、真实持久化 cache、崩溃恢复和并发下载协调。
7. 实现签名 capability / implementation manifest 与发布者信任链。
8. 对同一基础模型加载和切换 Adapter，并研究内存、SSD 和加速器之间的能力分页调度。


## Experiment 028：可续传 Chunk 层

027 的 committed cache 与 loader-visible snapshot 保持不变。028 只在 acquisition 前端增加 `ArtifactChunkPlan` 和 non-executable resume checkpoints：固定 chunk SHA-256 验证成功后才允许跨 attempt 保存；重启 acquisition 时重新验证 checkpoint，并从完整 chunk 边界发起 range read。全部 chunks 完成后仍执行 whole ArtifactDescriptor digest，再通过 027 的 atomic commit 发布。该层当前不代表 HTTP/OPFS 实现，也不认证 Chunk Plan publisher。


## Experiment 029：Crash-Safe Persistent Cache

029 将 027/028 的内存状态机映射到真实 filesystem：`committed/` 是唯一 executable namespace；`staging/` 和 `resume/` 始终不可执行。单 artifact commit 先把验证后的 bytes 写入 committed temp，flush + fsync 后以 `os.replace()` 原子发布，再 fsync 目录。verified resume chunks 使用相同 temp→rename 方式持久化；重启时会删除 staging/orphan temp，并检查 resume binding canonical hash 与 chunk 序列。5 个冻结场景通过子进程 `os._exit(91)` 在关键 durability point 硬退出，新的进程重新打开 cache 后仍保持 loader 隔离和 verified resume。该实验仍不等价于跨所有 filesystem 的掉电形式化保证，也不包含 HTTP/OPFS、多文件 transaction 或 publisher trust。

## Experiment 030：HTTP Transport Boundary

030 在 resumable acquisition 前增加真实 HTTP transport validation。URL、redirect 和 ETag 仍是不可信传输信息；offset>0 只接受与请求精确一致的 206/Content-Range，非 identity Content-Encoding 被拒绝，strong ETag 仅用于 If-Range 连续性。HTTP 验证成功仍不产生执行权，incoming bytes 必须继续经过 Chunk Plan、whole ArtifactDescriptor digest 与 crash-safe atomic committed publication。当前实验使用 localhost HTTP/1.1 fixture，尚未覆盖浏览器 Fetch/Service Worker、HTTP/2/3、TLS/CDN、OPFS 或多 GB 性能。

## Experiment 031：Concurrent Acquisition Coordination

031 在 HTTP/persistent acquisition 外围增加按 artifact content identity 分片的 single-flight lease。相同 artifact 的 requester 先做 verified cache fast-path；miss 后争用 process-local mutex + POSIX `flock`，获锁者在锁内再次检查 committed cache，只有仍缺失/损坏时才打开 source。leader 正常 commit 后 follower 只消费已验证 committed snapshot；leader 异常或硬退出时 kernel 自动释放 lease，follower 可利用 028/029 的 verified resume checkpoint 接管。不同 digest/version 使用不同 lock key，可并行 acquisition。

PersistentArtifactStore recovery 同时变为 live-lease-aware：031 格式的 staging/commit temp 如果对应 content lease 正被另一个进程持有，不会被 startup recovery 误删。该协调层不改变 trust root；lock/owner/PID 均不授予 execution authority。

## Experiment 032：Multi-Artifact Bundle Atomic Transaction

032 不重复解决 026 已经建立的 multi-artifact content binding，而是在 artifact cache 之上增加 implementation-generation publication boundary。完整 snapshot set 验证前，artifact 可以进入可复用 cache，但 active generation 不切换；完整集合通过后先持久化 Bundle Receipt，再以 `os.replace()` 原子更新 active pointer。pointer replacement 前崩溃保留旧 generation，replacement 后崩溃可恢复完整新 generation。loader 必须位于该 publication boundary 之后。Bundle Receipt 仍只是内容/组合证明，不认证发布者。

## Experiment 033：Publisher Identity / Signed Manifest Chain

033 在 content identity 之上增加 publisher authority。Capability Manifest 和 Implementation Manifest 的规范化 SHA-256 分别由 Ed25519 detached signature 授权，signature payload 绑定 publisher id、key id、object type 与 digest，并通过 domain separation 防止类型混淆。运行时 trust store 只保存显式 trusted public keys 与 revocation state；private signing key 不进入 VM。

对 publisher-enforced implementation，签名链验证发生在 artifact acquisition、bundle publication 与 loader 之前，并且每次 execution 都重新验证，所以已缓存 bytes/active generation 不能绕过 key revocation。同一 publisher 可以用多个 trusted key id 做 key rotation；当前实验不允许 capability publisher 与 implementation publisher 不同，delegation 留给后续研究。

033 仍不提供 freshness/anti-rollback：历史上合法签名的旧 manifest 如果 key 仍可信，其签名仍然有效。下一阶段需要把 monotonic version / signed release epoch / rollback floor 纳入独立验证边界，而不能错误地把“签名有效”等同于“版本最新”。

## Experiment 034：Signed Release Freshness / Anti-Rollback

034 把 033 的“签名有效”与“当前仍允许执行”分离。publisher 额外签署 `SignedReleaseEnvelope`，绑定 stable release scope、implementation id、monotonic release epoch 以及 Capability/Implementation manifest digest。运行时为每个 publisher+scope 维护单调 `ReleaseFloor`；低于 floor 的历史合法 release 以及同 epoch 不同 digest 的 equivocation 都在 acquisition/loader 前拒绝，key rotation 不会重置该 floor。

持久化模式使用 `freshness/pending` journal 关闭 bundle pointer 与 floor 更新之间的 crash window：pending 先 durable，随后发布完整 bundle generation，再发布 floor。重启时如果 active generation 与 pending implementation digest 一致就 finalize floor，否则丢弃 pending。该机制只保证“本客户端已经安全接受过的更高 release 不可回滚”，不提供全局最新性，也不能抵抗有权限回滚整个客户端磁盘快照的本地管理员。

## Experiment 035: neural execution boundary

Artifact loaders are no longer limited to deterministic JSON programs. The default loader registry now includes `vdnc.mlp-text-classifier/v1`, a strict learned-weight neural loader. The VM still treats the loader as trusted runtime code, while model/tokenizer bytes remain untrusted until their bound Artifact Descriptors verify. `register_declared_artifact_bundle_implementation()` separates implementation declaration from local installation, allowing a cold capability request to trigger verified acquisition transparently.

The execution authority remains layered: publisher/release authorization and exact Implementation Manifest identity authorize which artifacts/loader may be used; artifact verification establishes which bytes are executable; the neural loader performs computation over those same immutable snapshots; output Schema and verifier rules decide whether the neural candidate becomes a verified capability result.

## Capability Resolver（Experiment 038）

VNC-VM 现在支持两种兼容执行入口：旧程序可以继续显式绑定 implementation；新程序可以只声明 abstract Capability Manifest。当 `step.capability` 等于 Capability Manifest 的 abstract `capability_id` 且没有同名 concrete implementation 时，runtime 调用 Capability Resolver。

Resolver 不把 registry discovery 当作信任。候选必须先通过 manifest digest、publisher chain、release freshness、trusted loader 和 artifact availability 预检，才进入可执行候选序列。当前确定性策略优先 verified committed cache，其次 repairable，再其次 acquirable；同级按 bound bytes 和 implementation id 排序。选出的 exact Implementation Manifest 由 VM 内部注入现有 026+ 执行路径，应用无需知道模型名。若首选 implementation 在 acquisition/implementation 边界失败，Outcome Router 可尝试下一个已解析候选；输入 Schema 或 verifier policy 失败仍保守停止。

## Device / Resource-Aware Resolver（Experiment 039）

038 的 Resolver 只回答“哪些 implementation 可信且可获得”。039 在这个边界后增加资源 admission，但不改变应用侧 capability request。具体 implementation 可以注册独立 `ResourceProfile`，其中绑定 exact Implementation Manifest digest、当前 signed release epoch 与最低 RAM、free disk、CPU threads、required accelerators、supported architectures。Resource Profile 使用同 publisher namespace 的 Ed25519 detached signature，并要求 epoch 与当前 anti-rollback release 一致；未签名、改写、旧 epoch 回放、跨 publisher 或跨 implementation 重绑定的资源声明不能进入调度依据。

本地 `DeviceProfile` 与 publisher metadata 分离。默认 detector 从当前 host 读取物理 RAM、目标 filesystem free disk、CPU thread count、normalized architecture，并在本地 PyTorch 可用时探测 CUDA/MPS。Resolver 先做 038 的 capability/publisher/freshness/loader 信任预检，再做 signed Resource Profile 验证和 device compatibility。只有兼容 candidate 进入 cache-state ranking；同 cache state 下优先 authenticated minimum resource footprint 较低者。

资源 admission 在 concrete execution 前再次运行。默认 device provider 会重新探测本地状态，嵌入方也可注入自己的实时 provider；因此 resolution 后资源变化不会自动继承旧授权。039 仍把 Resource Profile 视为“受信 publisher 的声明”而不是测量证明：实际 peak RAM/VRAM、并发预算、质量/延迟/能耗和 WebGPU/WebNN/NPU 仍需后续实测/attestation 边界。


## Measured Runtime Budget Enforcement（Experiment 040）

039 的 signed `ResourceProfile` 是运行前的最低资源 admission；040 新增独立的 signed `RuntimeBudgetProfile` 作为运行后的最大资源 envelope。Budget Profile 绑定 exact Implementation Manifest digest、当前 anti-rollback release epoch，并由同 publisher namespace 签名；因此 missing/tampered/rebound/stale/cross-publisher budget 都不能进入执行授权。

Concrete loader 执行由本地 `ProcessRuntimeObserver` 包裹。observer 采样 process RSS，并测量 wall time 与 process CPU time；结果保存在本地 `RuntimeMeasurement`，成功 report 可携带 budget digest 与 measurement。若实际值超过 signed maximum，loader 输出被丢弃，Schema/verifier 不继续，Outcome Router 可以对下一个已解析可信 implementation fallback。measurement backend 不可用时 fail-closed。

040 不把 process-local sampling 描述成 hard isolation。它仍受共享进程噪声、allocator reuse 和采样粒度影响；真实 hard memory/latency containment 需要后续 separate worker + OS quota/kill boundary。

## Isolated Worker + File-Backed I/O Confinement（Experiments 041–042）

041 将 loader 从 host Python process 移入 fresh subprocess，由 parent supervisor 基于 signed `RuntimeBudgetProfile` 采样 child RSS/wall/CPU 并在越限时主动 kill；hard exit/exception/state mutation 不再直接破坏 host。041 的 artifact handoff 仍会把 verified bytes 复制到 worker temporary workspace。

042 对明确要求 confined worker 的 implementation 改用 `PersistentArtifactStore.file_snapshot()`。Host 对 committed 文件流式验证 size/SHA-256 并记录 path/device/inode/size，worker 在 loader 前重复 stat + whole-file digest 验证；因此 path replacement/inode swap 不能继承原执行授权。worker control directory 不再包含第二份完整 artifact，file-aware loader 可以直接 read-only mmap persistent cache 文件。

worker setup/start gate 完成后安装 Python audit-hook I/O policy。策略只允许 exact artifact 只读、Python interpreter/installed-library roots 只读以及 worker private control/scratch 读写；其它 host file 读写/删除/目录创建、artifact mutation、socket 与 subprocess 默认拒绝。该策略是 trusted Python loader 的 portable confinement prototype，不等价于 native-code-resistant OS sandbox。后续平台层仍需 macOS Sandbox / Linux seccomp or Landlock / Windows AppContainer 等权限边界。


## Platform OS Sandbox + Cache Attestation（Experiment 043）

042 的 Python audit policy 仍可被 native syscall 绕过。043 对要求 native sandbox 的 implementation 在 worker start gate 后、loader 之前启用平台 backend。Reference Linux 路径使用 unprivileged user/mount/network namespace、synthetic chroot、read-only exact-artifact bind mounts、private control/scratch child mounts 与 `no_new_privs`；Python audit hook 保留为 defense-in-depth，而不是内核权限边界本身。Darwin 提供实验 Seatbelt adapter，生产目标为独立签名 App Sandbox helper；Windows adapter 暂未实现并 fail-closed。

`PersistentArtifactStore(enable_cache_attestation=True)` 增加本地 authenticated fast path。Host 首次 whole-file digest 成功后，用 host-only 32-byte key 对 descriptor + device/inode/size/mtime_ns/ctime_ns 做 HMAC；后续 snapshot 只有在 HMAC、descriptor 与当前 stat tuple 全部一致时才是 `verification_mode=attested`。Attested worker 不再重新扫描 whole artifact，但仍验证 exact file identity/freshness；sandbox 不暴露 attestation key。任何 attestation miss/invalid/stale 都必须回到 whole-file SHA-256，不能把 MAC record 升格成新的 artifact trust root。

043 的 zero-rehash fast path 是 trusted-host 优化，不是文件系统形式化不可变证明，也不抵抗 root/admin/raw-disk 或整机快照回滚。对不具备可靠 metadata/host-key 隔离的平台必须关闭该 fast path。


## Native Inference Runtime in Platform Sandbox（Experiment 044）

043 的 OS sandbox 不再只承载 syscall probe。044 新增 `vdnc.torchscript-native-probe/v1` trusted loader，把真实 TorchScript binary model 作为 verified file artifact 交给 fresh worker；LibTorch runtime 在 sandbox 激活后加载只读模型并完成 native CPU inference。Worker protocol 回传 `native_inference_calls`，用于证明结果确实经过 native model forward。

Linux chroot backend 在 sandbox 前按 exact loader id preload LibTorch shared runtime，但不加载 model bytes；model 本身仍只在 sandbox 内打开。该模式保持 042 zero-copy、043 authenticated cache attestation、041 hard resource supervisor 与 JSON-only IPC。TorchScript 只是 reference runtime；native-runtime ABI 应保持 loader-id 可替换，后续将接入第二 backend。

## Experiment 045: backend-independent native capability execution

A capability request no longer needs to bind to one native model representation.  Experiment 045 registers both a TorchScript/LibTorch implementation and a `torch.export`/ATen implementation under the same `neural.transformer.probe` Capability Manifest.  Resolver authority is unchanged: discovery does not imply trust, and every candidate still passes publisher/release/resource/budget/artifact/loader checks before it may execute.

`torch.export.load()` lazily imports PT2 serialization modules.  To preserve the Experiment-043 chroot instead of whitelisting the full Python installation, the trusted export loader performs a loader-owned tiny ExportedProgram round-trip before sandbox closure.  This preloads runtime code only; the application model artifact itself is parsed after kernel confinement.  Both representations then use the same file-backed zero-copy/attestation handoff and supervised worker protocol.

This establishes cross-format portability inside the PyTorch native runtime family.  It is not evidence of semantic portability across independent engine families.

### Independent engine-family resolution (Experiment 046)

The capability resolver is not restricted to implementations sharing one model framework. Experiment 046 binds the same abstract capability to a PyTorch/ATen implementation and a standalone C/libm implementation with a separate runtime-neutral weight format. Both remain subject to the same manifest, publisher, release, resource, runtime-budget, cache-attestation, isolated-worker and OS-sandbox gates. Engine-specific runtime details stay behind the trusted loader boundary; application tasks and capability manifests remain engine-neutral.

## Native Capability Attestation（Experiment 049 candidate）

VDNC-VM 的能力来源不再假定都由 VM 自己下载 artifact。OS/browser 可以作为 platform-managed capability source，但其 API presence 或 self-description 不能直接变成 execution authority。049 引入 provider-neutral `NativeCapabilityContract`、trusted adapter observation、challenge evidence 和 content-bound `NativeCapabilityAttestation`。Resolver 在 fresh nonce、adapter trust、locality、modality、language/context、feature 与 challenge 全通过后才生成 opaque binding；上层任务字节码不包含 model/provider identity。

这里的 attestation 是 VM 内部证据记录，不是 TPM/Secure Enclave remote attestation。WebNN 只被视为 hardware-abstracted graph execution substrate，不能自动提升为 text-generation capability。后续需要把 native binding 接入完整 `NeuralCapabilityVM` execution/outcome router，并研究 OS/browser 更新后的 capability drift 与重新验证。
