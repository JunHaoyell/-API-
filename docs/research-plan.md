# 研究验证计划

## 要证明的命题

在选定任务集合上，VDNC VM 使用小型本地模型，在明显更低峰值内存下达到较大本地模型的相近任务完成率，并把额外推理限制在真正失败的步骤。

## 第一项任务

第一阶段只研究“依据本地资料生成结构化报告”。每个报告必须满足：

- 指定章节完整；
- 数字包含来源和日期；
- 引用能够定位到本地资料；
- 结论不超出证据；
- 输出符合预先声明的 Schema。

## 对照组

- 小模型单次生成；
- 小模型固定三轮反思；
- 小模型经过 VDNC VM 执行；
- 较大模型单次生成。

固定三轮反思用于判断“验证驱动计算”是否真的优于简单增加生成次数。

## 核心指标

- 任务完成率；
- 要求召回率；
- 事实和引用正确率；
- 峰值内存；
- 首字延迟和总延迟；
- 输入输出 Token 总数；
- 平均重试步骤数；
- 无效重试率；
- 每个成功任务的能耗或运行时间代理值。

## 首个成功门槛

只有同时满足以下条件，才继续投入能力虚拟化：

1. 相比小模型单次生成，任务完成率有稳定提升；
2. 相比固定三轮反思，使用更少的平均生成 Token；
3. 与较大模型相比，峰值内存显著降低；
4. 验证器产生的误判处于可接受范围；
5. 提升能够在未参与调试的新任务上复现。

## 消融实验

依次关闭以下组件，测量性能下降：

- 任务拆分；
- 检索；
- 确定性工具；
- 候选生成；
- 局部验证；
- 局部重试；
- 难度路由。

如果关闭某个组件没有显著影响，应从系统中删除它，而不是继续增加复杂度。

## 最大风险

- 小模型无法可靠生成任务图；
- 同一模型既生成又验证，产生相关错误；
- 多轮执行增加的计算超过较大模型单次生成；
- Adapter 组合产生能力干扰；
- 模型分页的加载延迟超过节省的计算时间；
- 测试集过窄，造成看似接近大模型的错误结论。

## 已完成实验

- 实验 001：困难算术中，Gemma 3 4B 的 direct 为 6/21，VDNC 为 21/21。
- 实验 002：混合算术中，adaptive 保持 36/36，并比全量 VDNC 减少约 25% 输入 Token。
- 实验 019：机器可读结果审计从通用标签的 8/10 错分降至 0/10，并保持关系安全拒绝零模型调用。
- 实验 020：结果驱动路由策略审计从 7/13 错误动作降至 0/13；gemma3:4b 的显式能力回退在三个 seed 下均通过原契约。
- 实验 021：完整能力契约指纹把浅层兼容判定的 5/12 错误降至 0/12；运行时强制执行 5/5，六题混合回归保持 6/6。
- 实验 022：可执行输入输出 Schema 把仅指纹边界的 8 次错误接受和 1 次错误能力选择降为零；六题与关系回归保持原结果。
- 实验 023：Schema 完整性加固把注册后变异、关键字静默失效、跨实例污染和布尔/数值枚举混淆四类实现层绕过从 4/4 降为 0/4；133 项单元测试全部通过。
- 实验 024：Capability Manifest 把抽象能力身份、完整契约与输入/输出 Schema 内容摘要绑定；旧 ID-only 边界对 8/8 对抗样例错误放行，内容绑定后为 0/8，2/2 正向控制保持可用；六个运行时场景全部符合预期，所有应拒绝场景 handler 调用数为 0，143 项单元测试全部通过。
- 实验 025：Verifier Profile 从契约字符串升级为内容绑定的独立执行边界；旧 generic verify 路径对 8/8 verifier 对抗样例错误放行，profile-bound 路径为 0/8，2/2 正向控制保持可用；7/7 运行时场景通过，4 个可预检拒绝场景 handler 调用为 0，3 个需要实际验证的场景 profile 执行计数为 3/3；155 项单元测试全部通过。
- 实验 026：新增独立 Implementation Manifest 与 Artifact Descriptor，把 concrete implementation、Capability Manifest、trusted loader 和 artifact size/SHA-256 内容身份绑定；025 的抽象能力边界对 8/8 concrete artifact 对抗样例无法识别，026 边界降为 0/8，2/2 正向控制保持可用；7/7 运行时场景通过，5 个 pre-loader 拒绝场景 loader 调用为 0，2 个成功路径实际消费 verified snapshot；165 项单元测试全部通过。
- 实验 027：新增 verified acquisition state machine，把 untrusted source、非执行 staging 与 committed cache 分离；naive 直接写 cache 基线在 8/8 acquisition 对抗场景违反安全不变量，staging + size/SHA-256 verification + atomic publication 后为 0/8，2/2 正向控制保持可用；8/8 运行时场景通过，所有 acquisition 拒绝场景 loader 调用为 0，自动 acquisition 7/7 次、成功 commit 3/3 次、所有场景结束 staging 残留为 0；180 项单元测试全部通过。
- 实验 028：在 027 前增加 content-bound resumable chunk layer；byte-offset-only resume 基线在 8/8 对抗场景违反续传安全不变量，固定 Chunk Plan + per-chunk SHA-256 + checkpoint revalidation + mandatory whole-artifact SHA-256 后为 0/8，2/2 正向控制保持可用；9/9 运行时场景通过，不执行场景 loader 调用为 0，已验证 chunk 复用 9/9，不可信 resume state 重置 4/4；190 项单元测试全部通过。
- 实验 029：新增 filesystem-backed `PersistentArtifactStore` 与 crash recovery；direct-file/offset persistence 基线在 8/8 对抗场景违反崩溃一致性不变量，staging/resume 隔离 + fsync + atomic replace + restart revalidation 后为 0/8，2/2 正向控制保持可用；9/9 运行时场景通过，5/5 子进程 `os._exit(91)` 硬崩溃点命中，不执行场景 loader 调用为 0，进程死亡后 verified chunk 复用 2/2，staging/resume 最终残留为 0；200 项单元测试全部通过。

现有结果支持确定性工具增强、保守路由、类型化验证结果、受原契约约束的能力切换、接口级兼容检查、调用值边界验证、Schema/Verifier 内容绑定、concrete artifact identity、verified acquisition、chunk-bound resume，以及受测 filesystem 上的单 artifact crash-safe persistent publication/recovery。027 已出现“本地缺失 artifact 在执行时自动取得”的零配置运行时行为；028 增加安全续传；029 进一步证明 verified chunks 与 committed artifact 可跨真实子进程硬退出恢复。实验 030 已证明受控 localhost HTTP/1.1 下的 Range/ETag/Content-Range 传输边界；033/034 已覆盖显式 publisher identity、key revocation 与 per-client signed-release anti-rollback。浏览器 OPFS/Fetch、HTTP/2/3/CDN、多 GB GGUF/ONNX/Adapter、Windows/网络文件系统并发语义、全球 freshness/transparency、GPU/VRAM quota、硬隔离与质量/性能感知调度仍未证明；process RSS/wall/CPU measured grant enforcement 已由 040 覆盖；自动 capability resolution 已由 038 覆盖，签名资源约束下的设备兼容性选择由 039 覆盖。
- 实验 030：把内存 range source 替换为真实本地 HTTP Range/ETag 语义；naive HTTP offset/validator 基线在 8/8 对抗场景违反传输安全不变量，严格 200/206 + Content-Range + identity encoding + strong ETag continuity + chunk/final digest 后为 0/8，2/2 正向控制保持可用；8/8 runtime 场景通过，4 个 non-execution 场景 loader 调用为 0，HTTP 请求 8/8、atomic commit 3/3；210 项单元测试全部通过。
- 实验 031：新增 content-keyed cross-thread/cross-process single-flight acquisition；无协调 baseline 在 8/8 并发对抗场景出现重复下载/重复 commit 或 requester 状态竞争，POSIX `flock` + 锁内 committed-cache recheck 后为 0/8，2/2 正向控制保持可用；9/9 runtime 场景通过，leader `os._exit(92)` 后 waiting follower 可接管并复用 verified chunk；并修复 startup recovery 误删 live staging 的组合漏洞；222 项单元测试全部通过。

- 实验 032：新增 multi-artifact bundle generation publication；确认 026 已能阻止错误 artifact 组合后，将研究缺口收紧为 rollout atomicity。per-artifact / early-pointer baseline 在 8/8 对抗场景违反 bundle publication 不变量，Bundle Receipt + durable generation record + atomic active pointer 后为 0/8，2/2 正向控制保持可用；9/9 runtime 场景通过，更新失败时 loader=0 且旧 generation 保留，`os._exit(93/94)` 分别验证 pointer replace 前后 crash 语义；232 项单元测试全部通过。

- 实验 033：新增 Publisher Identity / Signed Manifest Chain。Ed25519 detached signatures 分别授权 Capability Manifest digest 与 Implementation Manifest digest，runtime trust store 显式管理 trusted/revoked publisher keys；签名验证位于 acquisition/bundle/loader 之前并在每次执行重新检查。content-only legacy boundary 对 8/8 publisher 对抗样例错误放行，signed chain 后为 0/8、2/2 正向控制保持可用；9/9 runtime 场景通过，pre-loader reject loader calls=0，active-cache 后 key revocation 仍 1/1 阻断，不可信 primary → trusted fallback 1/1 成功。当前未解决 signed-manifest freshness/rollback、delegation、key expiry 与 transparency log。

- 实验 034：新增 Signed Release Freshness / Anti-Rollback。033 的 signature-only boundary 对 8/8 历史合法 release replay / freshness 对抗样例无法识别；`SignedReleaseEnvelope + monotonic ReleaseFloor` 后为 0/8，2/2 正向控制保持可用。9/9 runtime 场景通过，rollback/equivocation 的目标执行 loader calls=0；`os._exit(95)` 在 bundle active pointer 已切换而 floor 尚未提交时硬退出，重启 recovery 将 floor 从 1 finalize 到 5 并阻止旧 release；合法未来 release acquisition 失败不会提前抬高 floor。全项目 252 项单元测试通过。034 证明的是 per-client accepted-release anti-rollback，不等于全球最新性或硬件级 anti-rollback。

- 实验 035：完成项目第一次真实 neural capability execution。新增不预装 bytes 的 declared artifact implementation 注册路径、`neural.sentiment.classify` contract 与纯 Python learned MLP loader。空 persistent cache 下由 VNC-VM 自动 HTTP 获取 model+tokenizer（2 请求、2 commit、1 bundle publication），冻结 held-out corpus 8/8 正确并发生 8/8 次真实 neural forward pass；warm cache 额外 HTTP=0，新 registry 在 source 缺失时仍可从 persistent cache 离线推理；cache 篡改离线时 inference=0，有 source 时只修复损坏 artifact；publisher revocation 对已缓存模型仍在 inference 前生效。外部 AI API 调用为 0。035 证明了 end-to-end neural execution，但 reference model 仍是小型自定义格式，尚未证明标准 Transformer/GGUF/ONNX/safetensors runtime 与大模型性能。

- 实验 036：接入标准公开 pretrained Transformer checkpoint。新增 token-id probe contract 和最小 BERT-Tiny safetensors trusted runtime，执行 embeddings、两层 two-head self-attention、GELU FFN 与 residual LayerNorm，并以最终 CLS hidden state fingerprint 作为可验证输出。reference artifact 绑定公开 checkpoint 的精确 SHA-256/size；用户联网 Mac 已完成真实公网 cold acquisition：17,547,912-byte checkpoint、SHA-256 精确命中，4 个 probe 产生 4 个不同 fingerprint，warm HTTP=0，重建 registry 后 offline HTTP=0，外部 AI API=0；268 项测试通过，036 已冻结。

- 实验 037：将 BERT tokenizer 从应用侧 token-id preprocessing 升级为 Implementation Bundle 内的 verified executable dependency。新增 natural-language text probe contract 与 WordPiece trusted loader，绑定 17.5MB BERT-Tiny model + 231,508-byte/30,522-token uncased vocab；标准句 tokenizer ID 序列精确命中，model+vocab cold acquisition/offline restart、vocab tamper、accent normalization、overlength fail-closed 均已在本地同路径验证；全项目 274 项测试通过。真实公网 model+vocab acquisition 需由正常联网宿主运行 `experiments.reproduce_experiment_037` 后冻结。

- 实验 038：新增 Capability Resolver / Model-Independent Invocation。应用从 concrete implementation id 切换为只声明抽象 `neural.transformer.text-probe` Capability Manifest；resolver 仅接受 exact capability binding、当前 publisher/revocation、signed-release freshness、loader 与 artifact availability 预检通过的 implementation，并按 verified cache > repairable > acquirable、随后 total bytes / stable id 排序。implementation-centric / naive discovery 边界在 8/8 对抗场景违反解析不变量，trust-aware resolver 后为 0/8、2/2 正向控制不误拒绝；9/9 runtime 场景通过，可信过滤 4/4、自动 implementation fallback 1/1、无合格候选时 loader calls=0；全项目 284 项测试通过。可选公网路径把真实 BERT-Tiny + WordPiece bundle 放到同一抽象 resolver 后，并加入未受信 decoy 验证模型独立调用。

- 实验 039：新增 Device / Resource-Aware Capability Resolution。Resource Profile 绑定 exact Implementation Manifest digest 与当前 signed release epoch，并由同 publisher namespace 的 Ed25519 key 签名；旧 profile 不能跨更高 release epoch 回放。Resolver 将其与本地 Device Profile 的 RAM、free disk、CPU threads、architecture 和 accelerator 集合比较，并在 concrete execution 前再次检查。resource-unaware 038 边界在 9/9 设备/资源对抗场景违反解析不变量，039 后为 0/9、2/2 正向控制不误拒绝；11/11 runtime 场景通过，RAM/GPU/architecture/CPU/disk 自动降级 5/5、signed resource filtering 8/8、pre-loader non-execution loader calls=0；本机动态 probe 能选择 fitting implementation 并拒绝故意超出当前 RAM 的 candidate；全项目 295 项测试通过。039 证明 authenticated resource admission，不证明 publisher 资源声明的真实性；测量型资源校准/运行时预算仍待后续实验。


- 实验 040：新增 Measured Runtime Budget Enforcement。与 039 的 minimum `ResourceProfile` 分离，新增绑定 exact Implementation Manifest + 当前 signed release epoch 的 maximum `RuntimeBudgetProfile`，由同 publisher namespace 签名。ProcessRuntimeObserver 在 concrete loader 执行期间本地测量 peak RSS delta、wall time 与 process CPU time；测得超预算时输出在 Schema/verifier/capability grant 前被否决，并允许可信 fallback。039-style declaration-only boundary 对 8/8 runtime-budget 对抗场景错误放行，040 后为 0/8、2/2 正向控制不误拒绝；9/9 runtime 场景通过，4/4 real process measurements、RSS/wall/CPU 3/3 超预算阻断、primary over-budget fallback 1/1、measurement unavailable loader calls=0；全项目 306 项测试通过。040 不是硬 sandbox：GPU/VRAM、并发总预算、浏览器 accelerator accounting 与 separate-worker kill/OS quota 仍待后续实验。

- 实验 041：新增 Isolated Neural Worker / Supervised Hard Containment。040-style same-process/post-hoc boundary 在 8/8 containment 对抗场景违反隔离不变量；fresh subprocess worker 对 verified artifact 重新校验后等待 host start gate，host 采集 child baseline 并按 signed RuntimeBudgetProfile 监控 RSS delta/wall/CPU，越限主动 kill，之后降为 0/8、2/2 正向控制不误拒绝。10/10 runtime 场景通过：memory/wall/CPU hard kill 3/3，hard exit/ordinary exception containment 2/2，primary worker failure → trusted fallback 2/2，child process state 不回流 host 1/1，被杀 worker 后 host 继续执行 1/1；Experiment-035 learned MLP loader 也已在 fresh worker 中完成真实 neural forward。全项目 316 项测试通过。041 不是 cgroup/seccomp/macOS Sandbox/Windows Job Object 等 OS sandbox：采样型 supervisor 仍允许短暂 overshoot，filesystem/network/GPU 权限与多 GB zero-copy handoff 尚待后续实验。
- 实验 042：新增 Read-Only Zero-Copy Artifact Handoff + Worker I/O Confinement。041-style per-worker artifact materialization/unrestricted Python I/O 在 8/8 对抗场景违反新不变量；042 对 confined implementation 强制 filesystem-backed `ArtifactFileSnapshot`，host 流式验证 committed file 后只传 path/device/inode/size，child 在 loader 前重新验证并通过 read-only mmap 使用同一 artifact，完整 VM `copied_artifact_bytes=0`。worker 同时安装 default-deny Python audit policy，任意 host file 读写/删除/建目录、artifact mutation、socket、subprocess 7/7 阻断；private scratch 与 verified artifact mmap 保持可用，handoff inode replacement 1/1 fail-closed，11/11 runtime 场景通过。全项目 327 项测试通过。该 policy 不宣称 native-code/OS sandbox；下一阶段应把相同 worker/file-handoff protocol 映射到 platform-specific OS least-privilege sandbox。

- 实验 043：新增 Platform OS Sandbox + Authenticated Cache Attestation。042 的 Python-audit/file-backed worker 对 9/9 native-I/O/attestation 对抗场景违反新不变量；reference Linux backend 使用 unprivileged user/mount/network namespaces + chroot + read-only exact-artifact bind mount + `no_new_privs`，并以 host-only HMAC attestation 绑定 ArtifactDescriptor 与 device/inode/size/mtime/ctime，hardened 后为 0/9、2/2 正向控制不误拒绝。12/12 runtime 场景通过，native syscall kernel denial 5/5、attestation fast-path/fallback 4/4、full VM sandbox 1/1、scratch 1/1、host-survival 1/1；全量回归固定为两个 fresh-process test batch，得到 141/141 + 196/196 = 337/337 OK；043 reproduction 使用相同布局。当前 Linux backend 已在开发宿主真实验证；macOS `darwin-seatbelt-experimental` 需目标 Mac 复现，生产目标为 App Sandbox helper；Windows AppContainer/Job Object backend 尚未实现。

- 实验 044：新增 Real Native Inference Runtime Inside OS Sandbox。Reference implementation 将确定性 4→6→2 MLP 序列化为真实 TorchScript binary artifact，并由 LibTorch CPU runtime 在 043 的 fresh kernel-sandboxed worker 中通过 `torch.jit.load()` 执行。naive native-runtime integration 对 8/8 对抗场景违反边界；hardened 后 0/8、2/2 正向控制不误拒绝。12/12 runtime 场景通过：real native inference 2/2、native syscall denial 5/5、zero-copy 1/1、attested warm rehash elision 1/1、host survival 1/1、tampered artifact pre-worker rejection 1/1。回归为 141/141 + 196/196 + 10/10 = 347/347。TorchScript 仅作为 LibTorch reference backend；因当前 PyTorch 已标记其 deprecated，后续需以 ONNX Runtime/ExecuTorch 或 llama.cpp 做第二 native backend 交叉验证。

- 实验 045：新增 Native Backend/Format Equivalence and Automatic Fallback。应用继续只请求抽象 `neural.transformer.probe`；同一冻结 4→6→2 neural semantics 分别封装为 TorchScript/LibTorch 与 `torch.export`/ATen 两条 native 路径，并继续经过 publisher/release/artifact/resource/runtime-budget/cache-attestation/OS-sandbox 链。backend-specific legacy 边界在 8/8 portability/fallback 对抗场景失败，abstract capability resolver 后为 0/8、2/2 正向控制不误拒绝；10/10 runtime 场景通过，两个 native backend controls 2/2、canonical float32 equivalence probe 2/2、loader/artifact/acquisition/cache-state 驱动的自动 backend selection/fallback 4/4、无合格 backend 时 pre-worker rejection 1/1。为支持 `torch.export.load()` 在 Experiment-043 chroot 内执行，trusted loader 在 sandbox closure 前只用 loader-owned 1×1 ExportedProgram 预热 PT2 serialization 模块；application artifact 仍然只在 kernel sandbox 生效后解析。全项目分批回归为 141/141 + 196/196 + 10/10 (044) + 10/10 (045) = 357/357。045 证明的是 PyTorch runtime family 内的 cross-format/native-path portability，不等于 ONNX Runtime / llama.cpp 等独立 engine-family 交叉验证。

- 实验 045（目标 Mac 核心复现已完成）：用户在 Python 3.14.6 / PyTorch 2.12.1 / psutil 7.2.2 的 Apple Silicon Mac 上运行默认 reproduction，`darwin-seatbelt-experimental` 被检测为 available/kernel_enforced；legacy 8/8 portability failure、hardened 0/8 + 0/2 false reject、runtime 10/10、TorchScript↔torch.export equivalence 2/2、automatic backend selection/fallback 4/4、pre-worker rejection 1/1、targeted tests 10/10 均命中。该次未运行 `--full-regression`，因此 Mac 端不把 357/357 历史全量回归重复声明为已复现。

- 实验 046：新增 Independent Engine-Family Capability Execution。保留 `torch.export`/ATen 作为一条实现，同时新增不依赖 PyTorch/ATen forward 的 standalone C/libm engine；后者在 sandbox closure 前仅预加载 loader-owned C runtime，模型则是独立 200-byte float32 权重格式，并在 kernel sandbox 生效后由 C `fopen()` 读取 read-only verified artifact。engine-specific legacy 边界 8/8 portability/fallback 场景失败，engine-independent resolver 后 0/8、2/2 正向控制不误拒绝；10/10 runtime 场景通过，两个 independent native engine controls 2/2，两组 probe 的 raw float max-abs-diff ≤1e-6 且 backend-neutral canonical digest 2/2 一致，automatic engine selection/fallback 4/4、untrusted C engine filtering 1/1、无 engine 时 pre-worker rejection 1/1、外部 AI API=0。全量回归 141/141 + 196/196 + 10/10 (044) + 10/10 (045) + 10/10 (046) = 367/367。046 首次证明 VNC-VM 的 capability invocation 可跨出 PyTorch runtime family；standalone C 是审计友好的 reference engine，不等于 ONNX Runtime/llama.cpp 等工业 runtime 已验证。下一阶段优先接 ONNX Runtime；截至 2026-09-12，PyPI 已提供 CPython 3.14 macOS ARM64 wheel，但当前开发容器 DNS 无法访问 PyPI，因此不伪造本地 ONNX execution 结果。

- 实验 047（已冻结，目标 Mac 2026-09-12 复现）：ONNX Runtime 1.30.0 `CPUExecutionProvider` 已在 `darwin-seatbelt-experimental` (`available=True`, `kernel_enforced=True`) 内完成真实推理；legacy 8/8 portability/fallback failure → hardened 0/8、0/2 false reject，runtime 10/10，native engine controls 2/2，PyTorch/ATen ↔ ONNX Runtime numeric equivalence 2/2，automatic selection/fallback 5/5，untrusted ONNX filtering 1/1，no-engine pre-worker rejection 1/1，external AI API=0，targeted tests 11/11。047 因此完成“抽象 capability 可跨 PyTorch/ATen 与工业第三方 ORT engine family”的冻结证明。

- 实验 048（候选）：Browser Zero-Click Model Acquisition + OPFS + ONNX Runtime Web。使用与 047 完全相同的 529-byte ONNX artifact，在 Chromium 中由应用自动获取静态模型 bytes（无 file picker）、WebCrypto size/SHA-256 验证后写入 OPFS，并用 `onnxruntime-web` 1.29.0 WASM provider 本地执行。目标 enforcement 为 cold acquisition、browser restart 后 0 model fetch、source unavailable warm inference、cache corruption repair、tampered/truncated source fail-closed、不同输入本地输出变化、remote AI API=0。该实验明确把“用户无需手动下载模型”与“首次使用仍需要传输模型 bytes”区分开。开发容器的 Chromium 被策略阻止 localhost 导航，因此真实 OPFS/ORT-Web enforcement 必须由正常目标浏览器复现后才能冻结。

## Experiment 049：Native Capability Discovery / Attestation / Negotiated Binding

049 将 038–048 的 capability resolver 从“VM 自己管理的 implementation/artifact/engine”扩展到 OS / browser 已存在的神经能力。应用仍只声明 abstract capability contract；平台专用 adapter 负责 discovery，但 observation 本身不授予执行权。`NativeCapabilityAttestation` 将 live observation 与 challenge evidence、fresh probe nonce 内容绑定，resolver 只在 adapter trust、locality、modality/language/context/features 和 challenge 全部满足后返回 opaque binding。

本实验特别把 WebNN 作为 `neural.tensor.graph.execute` 低层能力处理，而不是因为 `navigator.ml` 存在就推断设备已经拥有 text generation model；同样，Chrome `downloadable/downloading` 状态只表示可 provisioning，不等价于 `available`。开发容器 deterministic boundary 为 legacy 8/8 failures → hardened 0/8、0/2 false rejects，enforcement 12/12。冻结仍需目标宿主至少一个真实平台语言能力 live challenge。

- 实验 050（候选）：建立 provider/OS/model-blind 的跨平台能力租约，确定性边界从 8/8 portability failures 降至 0/8，enforcement 18/18。冻结仍需要两个不同 OS 家族在同一契约摘要和语义 profile 下通过真实执行。
- 实验 051（已按声明冻结）：provider-blind `vdnc-cap-isa/0.1` 字节码通过 opaque lease 在目标 Mac 的 Chrome 平台本地模型上完成一次离线浏览器上下文调用，并在返回前强制验证；enforcement 21/21，外部 AI API=0。
- 实验 052 R2（已按声明冻结）：`vdnc-cap-isa/0.2` 增加 `raw → verified` 污点门控和寄存器引用。目标 Apple Silicon Mac 上，独立会话先通过离线结构化执行就绪挑战，随后 producer 与 consumer 两次 `cap.invoke` 全程在浏览器上下文离线状态执行，最终验证输出为 `{"result": 7}`；公开结果不含 provider 身份，外部页面请求和外部 AI API 均为 0。确定性边界为 legacy 8/8 failures → hardened 0/8、0/2 false rejects，enforcement 21/21，全量回归 450/450、1 项预期条件跳过。该结论不扩展为 packet-level 隔离或跨 OS 实证。
- 实验 053（已按声明冻结）：`vdnc-cap-isa/0.3` 增加 `cap.join`，只允许不同 `VERIFIED` 寄存器的直接引用进入汇合；任一分支验证失败时，join 与 consumer 均不执行，VM 保留成功分支摘要、部分执行图和验证链，但不序列化失败 RAW 值。register-presence baseline 8/8 adversarial failures → hardened 0/8、0/2 false rejects，enforcement 22/22。目标 Apple Silicon Mac 的 Chrome 152.0.7977.84 在离线就绪挑战后，以三个独立会话离线执行 left/right/consumer，验证 `3 + 4 = 7`，外部页面请求和外部 AI API 为 0；全量回归 464/464、1 项预期条件跳过。结论限于顺序 branching DAG，不扩展为并行调度、packet-level 隔离或跨 OS 实证。
- 实验 054（已按声明冻结）：`vdnc-cap-isa/0.4` 增加 `cap.parallel`。各分支从同一组前 VERIFIED 快照读取，允许并发执行，但仅在全部调用与验证成功后原子提交整组寄存器；任一失败均保持整组未提交并阻止 join/consumer。相反完成顺序下成功与失败公开证据均一致。partial-publication baseline 8/8 adversarial failures → hardened 0/8、0/2 false rejects，enforcement 23/23。目标 Mac Chrome 实测两个独立分支 prompt 同时 in-flight，之后才执行 consumer；三次调用均在浏览器上下文离线状态，结果 `3 + 4 = 7`，外部请求/API 为 0；全量回归 477/477、1 项预期跳过。结论不宣称底层硬件同时执行、hard cancellation、packet-level 隔离或跨 OS。
- 实验 055（已按声明冻结）：`vdnc-cap-isa/0.5` 增加 `cap.parallel.deadline`。超时会封存执行代并保持整组零提交；已完成 sibling 和之后到达的 host future 都不能回写寄存器或触发 consumer。deadline-aware adapter 通过随机 fence token 防止旧执行代结果混入。legacy 8/8 adversarial failures → hardened 0/8、0/2 false rejects，enforcement 22/22。目标 Mac Chrome 的 120s 正向 deadline 流程通过；独立 1ms 探针使两个真实平台 prompt 经 AbortSignal 在 5.59ms 后拒绝，verified commit=0、consumer invocation=0。全量回归 489/489、1 项预期跳过，外部请求/API=0。该结果不证明底层服务计算立即停止，也不等于 process hard kill。
- 实验 056（已按声明冻结）：把 035–047 的签名实现解析/安全获取链与 049–055 的 provider-blind lease/Capability ISA 链接入同一个 trusted host。`cap.bind` 不再必须由应用预注入 lease；host 先验证 native attestation，再解析签名 managed implementation，并要求发布者签名的语义挑战证据绑定 exact semantic profile、Capability Manifest 与 Implementation Manifest。native 失败可进入已验证 managed fallback；执行时重新检查 native/发布者/语义权限并冻结 bind-time implementation identity。legacy 8/8 adversarial failures → hardened 0/8、0/2 false rejects，enforcement 26/26，相关测试 53/53，全量回归 506/506、1 项预期跳过。native 与 managed 控制使用相同 bytecode、program digest 与公开 execution graph digest，外部 AI API=0。当前 managed 控制是确定性签名 executable artifact，native 控制是 attestation fixture；下一道 live gate 是在目标 Mac 上以同一 `cap.bind` 字节码真实切换平台语言模型与 signed ONNX acquisition/sandbox 路线。详见 [Experiment 056](experiment-056-unified-native-managed-capability-binding.md)。
- 实验 057（已按声明冻结）：在统一 `cap.bind` 后接入 047 的真实 ONNX Runtime `CPUExecutionProvider`，目标 Mac 空缓存时经签名解析和精确摘要获取 1 次本地 source、提交 1 次工件，再在 `darwin-seatbelt-experimental` 隔离 worker 中完成 native inference；重建 VM 并完全移除 source 后，同一字节码从认证持久缓存离线运行，acquisition/source open=0，输出和公开执行图摘要一致。6/6 定向测试与 512/512 全量回归通过、1 项预期跳过，外部 AI API=0。本轮 source 是本地确定性字节流，不重新声称公网下载；还没有同一语义下真实平台 native adapter 与 managed ONNX 路线的 live 切换。详见 [Experiment 057](experiment-057-real-onnx-unified-lease.md)。
- 实验 058（已按声明冻结）：选择共同 `neural.sentiment.classify` 语义契约，在目标 Mac 让同一条 `cap.bind → cap.invoke → cap.verify → ret` 字节码分别执行 Chrome 本地 `LanguageModel` 和签名的 035 learned MLP。Chrome 在浏览器上下文离线状态通过正负两项就绪挑战，对 8 条冻结英文短语分类 8/8 正确；签名 MLP 经本地 HTTP 精确获取 model+tokenizer 2 件工件、提交 2 次并完成 8 次真实神经前向，也为 8/8。每条输入的两条路线输出、program digest、execution graph digest 与 verification chain digest 一致；Chrome 路线不触发 managed 下载，外部页面请求和 AI API 均为 0。6/6 定向、29/29 相关及 518/518 全量回归通过，1 项预期跳过。结论限于单机、二分类、8 条冻结语料的实证一致性；不宣称一般语义等价、跨 OS、Chrome 首次模型 provisioning 或本情感能力的 ONNX sandbox。详见 [Experiment 058](experiment-058-live-native-managed-semantic-switch.md)。
- 实验 059（已按声明冻结）：`vdnc-cap-isa/0.6` 新增 `cap.invoke.consensus`，至少 2 个见证且覆盖至少 2 类路线的严格一致结果才能进入 RAW，且仍必须经 `cap.verify` 后才能返回；两个 managed implementation 仍只算一类路线。目标 Mac 上，Chrome 本地模型与签名 learned MLP 对 8 条不与训练集或旧冻结集完整重合的短句达成 8/8 跨路线共识，每题的预期标签不进入字节码，只用于事后评分。实时注入的 adapter 结果篡改使两路分歧，VM 拒绝且 verified 提交为 0；managed-only 单路线也被拒绝。15/15 定向与 533/533 全量回归通过，1 项预期跳过，外部页面请求/API 为 0。共识不等于真值，相关错误仍可通过；下一阶段应引入不依赖已知答案的变形关系验证。详见 [Experiment 059](experiment-059-cross-route-consensus-unknown-inputs.md)。
- 实验 060（已按声明冻结）：新增严格 `equals_ref` / `not_equals_ref` 变形关系验证。原句先经 native+signed-managed 共识并进入 VERIFIED，变换句再独立执行跨路线共识，只有两者满足预声明关系才提交第二个值。目标 Mac 的 2 组改写不变和 2 组情感极性替换共 4/4 通过，每组 4 次真实路线调用，字节码不包含每题正负答案。故意声明错误关系的 live control 在 4 次执行后拒绝，变换 RAW 未提交。6/6 定向、539/539 全量回归通过，1 项预期跳过，外部请求/API 为 0。它可发现部分相关错误，但仍不证明标签真值或任意改写关系。详见 [Experiment 060](experiment-060-metamorphic-cross-route-verification.md)。
- 实验 061（已按声明冻结）：新增可持久化 App 会话边界，以精确程序摘要实现幂等提交，并在执行前后原子持久化状态。只有类型正确且 `verified=true` 的 VM 结果能进入 completed 公开记录；queued/running/interrupted/failed 均不公布结果。进程重启会将 running 恢复为 interrupted、清除潜在半成品并允许重试；失败仅显示类型化状态，不显示异常文本或路线身份。端到端探针和定向测试 10/10，全量回归 549/549，1 项预期跳过。当前是可供 UI 调用的单进程服务边界，还不是已打包 App；下一步是本机认证 IPC、多进程锁和取消/进度协议。详见 [Experiment 061](experiment-061-durable-app-session-boundary.md)。
- 实验 062（已按声明冻结）：将持久会话层暴露为本机 Unix-domain socket，以同用户 peer credential、256-bit 随机令牌常数时间比较、0700/0600 权限和非阻塞写进程锁限制 UI↔daemon 边界。协议支持 submit/get/run/cancel 与固定进度阶段；取消在 VERIFIED 结果提交前再次检查，确保已取消结果不公布。目标 Mac 探针 6/6、定向 17/17、全量 556/556 通过，1 项预期跳过。取消目前是协作式提交封锁，不声称底层计算已硬终止；仍待 Keychain、launchd、签名 App 包与 UI。详见 [Experiment 062](experiment-062-authenticated-local-app-ipc.md)。
- 实验 063（已按声明冻结）：生成可双击的 arm64 AppKit 技术预览 `dist/VDNC Preview.app`。UI 只提交高层 sentiment intent，守护进程内可信编译 provider-free Capability ISA，运行 App 内置的签名本地 MLP，并只显示 VERIFIED 结果。App 自动启动 062 IPC daemon，退出后 daemon/socket 清理；禁止 bundle 内 Python bytecode 写入，运行后临时签名仍有效。目标 Mac 原生 App 探针 6/6、preview 测试 4/4、全量 560/560，1 项预期跳过，无 API key、无手动模型下载。当前仍依赖本机 Python 3.14、仅支持英文二分类，且未做 Apple 公证，因此是本机研究预览而非可分发 beta。详见 [Experiment 063](experiment-063-native-macos-technical-preview.md)。
- 实验 064（已按声明冻结）：移除 063 的目标机 Python 依赖。App 内嵌 universal Python 3.14、所需标准库与第三方包、VDNC service、签名模型/tokenizer，以及执行闭包实际使用的 OpenSSL/zstd 动态库；Mach-O 路径改为 App-local，并对修改过的原生扩展和完整 App 重新签名。目标 Mac 探针 10/10：真实 VERIFIED 推理后的解释器前缀和模块来源全部位于 App 内，动态映射含 34 个 App-local image、已安装 Python framework 为 0，原生 App 子探针 6/6，外部 AI API=0。定向 9/9、全量回归 565/565、1 项预期跳过。生成物约 79 MiB；构建机仍需 Python.org 3.14 与 Apple 工具，且尚未完成 Developer ID、公证、第二台干净 Mac 安装、许可证清单、Keychain 与多能力 UI。详见 [Experiment 064](experiment-064-self-contained-python-runtime.md)。
