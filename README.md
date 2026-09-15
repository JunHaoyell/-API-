# 验证驱动的神经能力虚拟机

这是一个本地优先的最小原型，用来验证一个核心循环：把任务表示成可执行任务图，按依赖调用能力模块，对每一步进行确定性验证，并且只重做失败步骤。

当前版本包含：

- JSON 任务字节码与严格的加载检查；
- 带依赖关系的任务图执行器；
- 可插拔能力注册中心；
- 本地模型、计算器和模板能力；
- 非空、必需内容、JSON、数值相等、句数限制和证据数字约束验证器；
- 验证失败后的定向修复和有限重试；
- 可区分完成、验证耗尽、契约矛盾、语义不支持、能力错误和意外执行错误的机器可读结果；
- 对能力输入、输出、验证器配置和版本生成规范化契约指纹；
- Capability Manifest v2 绑定 Schema 内容摘要和 verifier profile 语义摘要；
- 独立 verifier profile registry，在 handler 前执行 profile readiness / rule-policy 预检，并在输出后通过绑定 profile 实际验证；
- 两级 capability/implementation manifest：抽象能力保持可替换，具体实现绑定 trusted loader 与 artifact 内容摘要；
- artifact store 在执行前校验 size + SHA-256，并把同一份已验证不可变 snapshot 交给 loader；
- Ollama 本地模型后端以及无需模型的演示后端；
- 可追踪每一步尝试和验证结果的执行报告。

## 运行演示

无需安装依赖：

```bash
python3 -m vdnc_vm run examples/calculation.json --backend demo
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

如果本机已经启动 Ollama，并且已经下载模型：

```bash
python3 -m vdnc_vm run examples/local-writing.json --backend ollama --model qwen3:4b
```

也可以直接提交自然语言任务。系统会先用本地模型编译任务，再执行经过检查的任务字节码：

```bash
python3 -m vdnc_vm ask "计算 25 乘以 4，并用一句中文说明结果" --model gemma3:4b --show-program
```

语义编译器最多尝试三次，并限制步骤数量和能力白名单。模型不能通过编译结果任意调用网络、文件或 Shell。

对于能够可靠解析的基础算术，系统采用确定性编译，不调用模型生成任务图。复杂任务才进入本地模型编译和修复流程。

## 对比基准

同一组任务可以分别用模型直接回答、完整 VDNC VM 和自适应路由执行，并比较通过率、耗时、调用次数、Token、重试和进入 VDNC 的次数：

```bash
python3 -m vdnc_vm benchmark benchmarks/arithmetic.json --models gemma3:4b qwen3.5:9b --output benchmark-results.json
```

基准采用相同的最终验收规则检查两种模式。详细报告会保留每个任务的输出和错误原因。
每个模型会先预热一次，预热调用不计入结果，避免首次模型加载时间只落在其中一个对照组。
基准默认关闭模型的思考模式，避免简单任务产生大量不必要的内部推理 Token。复杂推理实验可以添加 `--think`，并作为单独一组结果记录。

自适应模式先让模型直接回答并进行相同验收；只有直接结果失败时才进入 VDNC。它用于避免在简单任务上固定支付任务编排和长证据提示的成本。

当前自适应路由器还会在执行前识别大数和小数计算风险。这类任务直接进入 VDNC，避免先调用模型、失败后再重复计算。这个规则路由器是后续学习型难度路由器的基线。

更难的算术集适合用三次重复和轮换执行顺序，减少缓存、热机和偶然输出对结论的影响：

```bash
python3 -m vdnc_vm benchmark benchmarks/hard-arithmetic.json --models gemma3:4b --repetitions 3 --output hard-results.json
```

混合测试集同时包含简单与困难任务，用于评估自适应路由的选择性：

```bash
python3 -m vdnc_vm benchmark benchmarks/mixed-arithmetic.json --models gemma3:4b --repetitions 3 --output mixed-results.json
```

结构化数据测试集覆盖筛选、计数、求和、平均值、最大值和最小值：

```bash
python3 -m vdnc_vm benchmark benchmarks/structured-data.json --models gemma3:4b --repetitions 3 --output structured-results.json
```

先快速检查自然语言到任务程序的完整链路，可以只跑一轮端到端模式：

```bash
python3 -m vdnc_vm benchmark benchmarks/structured-data.json --models gemma3:4b --modes e2e --repetitions 1 --compiler-attempts 1 --timeout-seconds 30 --output structured-e2e-smoke.json
```

基准运行时会逐项显示进度。`--modes` 可选择 `direct`、`vdnc`、`adaptive`、`cascade`、`selective`、`e2e`；`selective` 只根据用户原始请求识别高关系风险任务并直接送入 VDNC，其余任务使用快速级联。`--timeout-seconds` 限制每次本地模型调用的等待时间，`--compiler-attempts` 控制无效程序的编译次数。

需要检验模型在不同采样轨迹下的稳定性时，使用 `--temperature 0.2 --seeds 11 23 37`。温度为 0 时，更换 seed 仍可能得到相同的贪心解码结果。每个 seed 运行一轮，同轮各模式共享 seed；设置 `--seeds` 后不再使用 `--repetitions` 的轮数。每条详细结果都会保存实际 seed 和温度。

`routing` 模式只评估请求风险路由，不启动或调用模型。基准案例需要提供 `expected_vm_route`，可用于独立测量高风险召回率和普通任务误报率。

对于明确写出记录或资料、必须内容、禁止内容及长度限制的中文写作任务，编译器会直接生成 `tool.literal → model.text` 契约，不消耗模型调用。`e2e` 模式会从原始请求重新编译，可用于验证这条完整路径，而不是复用基准中预先定义的程序。

使用 `--skip-warmup` 可以跳过模型预热。若任务随后需要模型，首次调用的冷启动时间会正常计入该任务；若所有任务都由确定性前端处理，Ollama 不会被调用。

当测试用例同时提供参考任务程序和 `required_capabilities` 时，基准会增加 `e2e` 模式。该模式忽略参考程序，让本地模型从原始自然语言重新编译；只有编译结果实际使用指定能力并通过最终验收才算成功。

Ollama 的 HTTP 地址默认为 `http://127.0.0.1:11434`，它是本机进程间通信，不是云端 API。

## 任务字节码

每个步骤声明所需能力、依赖、输入和验收规则：

```json
{
  "version": "0.1",
  "goal": "计算 12 × 7 并解释结果",
  "final_step": "explain",
  "steps": [
    {
      "id": "calculate",
      "capability": "tool.math",
      "fallback_capabilities": [],
      "input": {"expression": "12 * 7"},
      "acceptance": [{"type": "equals", "value": "84"}]
    },
    {
      "id": "explain",
      "capability": "model.text",
      "instruction": "用一句中文说明计算结果。",
      "depends_on": ["calculate"],
      "control_dependencies": [],
      "acceptance": [
        {"type": "non_empty"},
        {"type": "contains", "value": "84"}
      ]
    }
  ]
}
```

这不是最终的模型格式标准。它先固定运行时边界，后续可以增加自然语言语义编译器、可签名能力包、Adapter 动态加载和设备资源调度。

## 设计原则

1. 确定性工具优先于模型猜测。
2. 验收条件与任务一起生成，不能在输出后临时改变。
3. 失败只回滚到具体步骤。
4. 每一步都有重试上限，防止无限反思。
5. 模型后端只是能力之一，运行时不绑定特定模型供应商。

## 依赖角色

`depends_on` 声明步骤运行前必须成功的全部依赖。可选的 `control_dependencies` 是其中的子集：它们只允许或阻止后续执行，输出不会进入消费者能力或验收规则的上下文。其余依赖是数据依赖，输出会作为已验证证据传递。旧程序省略该字段时，所有依赖保持原来的数据依赖语义。

例如关系检查可以控制写作是否运行，但详细证明轨迹不应成为写作素材。该隔离由 VM 运行时统一实施，不依赖模型后端识别具体工具名称。控制输出仍保留在执行报告中；它不是日志保密机制。设计与审计见 [实验 018](docs/experiment-018-typed-dependency-roles.md)。

## 执行结果

验证器会为每次尝试记录 `verified`、`verification_failed`、`contract_conflict` 或 `unsupported`。能力边界还可产生 `input_schema_failed`、`output_schema_failed`、`schema_unavailable`、`verifier_unavailable`、`verifier_binding_mismatch`、`verifier_policy_failed` 或 `verifier_error`。VM 和基准报告把这些状态归并为明确的完整任务结果，不用通用异常掩盖失败阶段。

普通成稿未通过可以在预算内修复；证据与契约矛盾、当前关系语义不支持以及能力错误会立即停止。基准同时保留 `passed` 和 `outcome`：安全拒绝没有完成用户要求，所以 `passed` 为假，但不再与普通生成失败混在一起。设计、冻结审计和零模型端到端结果见 [实验 019](docs/experiment-019-machine-readable-outcomes.md)。

## 能力回退路由

步骤可用 `fallback_capabilities` 声明最多三个兼容的替代能力。VM 保持步骤的 `input`、`instruction`、依赖与 `acceptance` 不变，只切换能力实现。普通验证失败先消耗当前能力的 `max_attempts`，然后才切换；`unsupported`、`capability_error` 以及 capability-specific 的 verifier unavailable/error 可切换兼容实现；`verifier_policy_failed` 属于任务验收契约问题，禁止通过 fallback 绕过；`contract_conflict`、意外错误与未知状态保守停止。

执行报告会保存每个候选实际使用的能力、最终选中的能力，以及每次 `retry`、`fallback`、`complete` 或 `stop` 决策。benchmark 将步骤内的能力切换与“直接模式进入 VDNC”分开计数。路由策略、三 seed 本地模型实验和限制见 [实验 020](docs/experiment-020-outcome-aware-capability-routing.md)。

## 能力契约指纹

编译器为每个内置步骤附加 `capability_contract`，包含 `input_schema`、`output_schema`、`verifier_profile` 和 `version`。VM 对规范化 JSON 计算 SHA-256，并在调用处理器前与注册中心的能力描述符比较。缺失描述符或指纹不符会成为 `capability_error`；如果还有替代能力，路由器只继续检查下一项，不执行不兼容处理器。

手写的旧 0.1 程序可以省略描述符并以 `legacy_unchecked` 运行。语义编译器生成的新程序默认带指纹。该指纹验证接口声明是否一致，但尚未验证实现制品或发布者身份。兼容性审计、运行时强制执行和模型回归见 [实验 021](docs/experiment-021-capability-contract-fingerprints.md)。

## 可执行 Schema 边界

严格步骤在处理器执行前检查完整输入信封，在处理器返回后、验收规则运行前检查输出。输入违约立即停止且不会调用任何处理器；输出违约不重试当前实现，有兼容替代能力时可以切换。未安装 Schema 文档会保守停止。每个尝试和路由事件都保存独立的输入、输出 Schema 状态。

内置 Schema 使用一个拒绝未知关键字的受限结构化方言。它覆盖类型、必填字段、对象属性、数组项、枚举、长度和格式模式，不替代关系真值与证据接地验证。12 例对抗集把仅指纹边界的 8 次错误接受和 1 次错误能力选择降为零；本地模型与关系回归保持原结果。实现、威胁边界和复现方法见 [实验 022](docs/experiment-022-executable-schema-boundaries.md)。

## Schema 完整性加固

实验 023 继续检查“验证器自身是否可被修改”。注册中心现在对 Schema 做防御性复制，内部文档不再通过公开引用暴露；默认内置 Schema 每次重新构造，实例之间不共享可变文档；会被静默忽略的关键字组合在注册阶段直接失败；`enum` 使用 JSON 类型语义，不再把 Python 的 `True == 1` 当成合法枚举命中。

四个针对实验 022 的实现层绕过场景从 4/4 可利用降为 0/4，133 项单元测试保持全通过。注册中心还提供规范化 Schema SHA-256，为下一阶段把 Schema 内容摘要绑定到能力 manifest 做准备。复现和边界见 [实验 023](docs/experiment-023-schema-integrity-hardening.md)。

## Capability Manifest 内容绑定

实验 024 把实验 021 的 ID-only `CapabilityContract` 推进为内容绑定的 `CapabilityManifest`。024 原始格式为 Manifest v1，绑定抽象 `capability_id`、完整契约、输入 Schema SHA-256 和输出 Schema SHA-256。实验 025 将当前运行时升级为 Manifest v2，并额外绑定 verifier profile SHA-256。运行时在 handler 执行前比较预期与实际 manifest，并重新核对当前安装 Schema 与 verifier profile 的内容摘要。

这层绑定刻意不包含具体 registry handler 名：不同实现只要声明并实际满足同一个抽象 capability manifest，仍可以作为兼容候选；同一 Schema ID 如果内容被替换，则会在执行前拒绝。冻结审计中，旧 ID-only 边界对 8/8 manifest 对抗样例错误放行，内容绑定后降为 0/8，2/2 正向控制保持可用；六个运行时场景全部符合预期，所有应拒绝场景的 handler 调用数为 0。143 项单元测试全部通过。设计、威胁模型和复现见 [实验 024](docs/experiment-024-capability-manifest-binding.md)。

这里的 cryptographic binding 仍只指 SHA-256 内容绑定，还没有发布者签名或信任根。`verifier_profile` 已在实验 025 升级为独立执行边界；024 当时尚未覆盖的 concrete model/Adapter/WASM/ONNX artifact identity 已由实验 026 的独立 Implementation Manifest 层开始解决。

## Verifier Profile 执行边界

实验 025 将 `verifier_profile` 从能力契约里的字符串升级为声明式、可摘要、可执行的验证配置。当前 profile 绑定 `engine_id`、`normalizer_id`、最低规则数量、必需规则类型和允许规则集合；Manifest v2 保存 `verifier_profile_sha256`。运行时必须确认 profile 已安装、digest 与 manifest 一致、当前 acceptance 满足 profile 最低政策，然后才允许 handler 执行；handler 返回后也必须通过这个绑定 profile 调用验证引擎。

这堵住了两个以前真实存在的绕过：空 acceptance 会被 generic `verify()` vacuously 接受；`relations_valid` 也可以被偷换成普通 `non_empty`。冻结审计中旧路径对 8/8 对抗样例错误放行，025 边界降为 0/8，2/2 正向控制保持可用。运行时 7/7 场景通过：4 个可预检拒绝场景的 handler 调用为 0；3 个确实需要输出后验证的场景实际 profile 执行 3/3。全项目 155 项单元测试通过。详见 [实验 025](docs/experiment-025-verifier-profile-execution-boundary.md)。

需要注意：输出语义本身只有在 handler 产生候选后才能验证，因此“handler 前停止”只适用于 profile 缺失、profile digest 漂移和规则政策不满足等可预检问题。输出验证失败时，handler 已执行，但不会产生 verified capability grant。

## Artifact / Implementation 身份绑定

实验 026 没有把具体模型 hash 塞进 Capability Manifest，而是新增独立 `ImplementationManifest`。Capability Manifest 继续表示抽象能力；每个具体 implementation 用自己的 manifest 绑定 `capability_manifest_sha256`、`loader_id` 和一个或多个 Artifact Descriptor。Artifact Descriptor 绑定 `artifact_id`、role、media type、size 与 SHA-256。

Artifact-backed implementation 在执行前必须有调用方预期的 Implementation Manifest。运行时比较实际/预期 implementation digest，核对 implementation→capability 关系，确认 trusted loader 存在，再验证本地 artifact bytes。通过验证后生成不可变 snapshot，并把这同一份 bytes 交给 loader。损坏或缺失 artifact 可以 fallback 到另一个拥有自己合法 Implementation Manifest、但满足同一抽象 Capability Manifest 的实现；如果步骤根本没有建立 expected implementation binding，则保守停止。

冻结审计中，实验 025 的抽象能力边界对 8/8 concrete artifact 对抗样例无法识别，026 降为 0/8，2/2 正向控制保持可用。运行时 7/7 场景符合预期；5 个 pre-loader 拒绝场景的 artifact loader 调用总数为 0，需要真实执行 verified snapshot 的场景为 2/2。全项目 165 项单元测试通过。设计与限制见 [实验 026](docs/experiment-026-artifact-identity-binding.md)。

这里仍没有发布者签名、真实网络分发或大模型 mmap 完整性方案。SHA-256 只回答“当前 bytes 是否与可信 expected manifest 一致”；expected manifest 自身来自谁、如何安全下载与原子写入缓存，是后续实验。

## Verified Acquisition 与原子缓存发布

实验 027 在实验 026 的 Artifact Identity Binding 前增加 acquisition state machine。下载源只作为不可信 byte source；执行授权仍来自 Implementation Manifest 已绑定的 Artifact Descriptor。缺失或损坏 artifact 如果存在绑定 source，运行时自动把 incoming chunks 写入不可执行 staging，完成后检查 size + SHA-256，只有验证成功才发布到 committed cache；loader 只能读取 committed snapshot。失败下载会清理 staging，并且不会覆盖已有合法 committed artifact。

冻结 acquisition 审计中，incoming chunks 直接写可执行 cache 的 naive baseline 在 8/8 对抗场景违反安全不变量；staging + verified atomic commit 后为 0/8，2/2 正向控制保持可用。运行时 8/8 场景通过：缺失 artifact 可以无手动下载步骤自动获取并执行，错误内容和中断均在 loader 前停止，损坏 cache 可从绑定 source 自愈，primary acquisition 失败可以 fallback，已有合法 cache 时 source open 为 0。全项目 180 项单元测试通过。详见 [实验 027](docs/experiment-027-verified-acquisition-and-atomic-cache.md)。

这里的 atomicity 目前是单 artifact 的内存 committed-state publication，不等价于真实 filesystem rename/fsync、浏览器 OPFS transaction、多文件 bundle 原子提交或断点续传。027 也没有解决 publisher identity；source 名称/URL 本身不被视为信任根。

## 可续传 Chunk 验证

实验 028 将 027 的“失败后整份重下”升级为 chunk-bound resume。运行时使用 `ArtifactChunkPlan` 固定 chunk size，并为每个 chunk 绑定 SHA-256；只有完整且逐块验证的 chunk 可以留在不可执行 resume checkpoint。下一次 acquisition 会先重新验证已有 chunks，再从完整 chunk 边界请求 range。source 换版本、本地 checkpoint 损坏、错误 Range response 或 chunk mismatch 会清理不可信 resume state。即使所有 chunk 检查成功，最终仍必须通过 026 的 whole-artifact SHA-256，再进入 027 的 atomic committed-cache publication。

冻结审计中 byte-offset-only resume 对 8/8 对抗样例违反续传安全不变量；chunk-bound verified resume 降为 0/8，2/2 正向控制保持可用。9/9 运行时场景通过，不执行场景 loader 调用为 0，验证 chunk 复用 9/9，不可信 checkpoint 重置 4/4；190 项单元测试通过。详见 [实验 028](docs/experiment-028-resumable-chunk-verification.md)。

当前 Range source 与 checkpoint 仍是内存原型；真实 HTTP Range/Content-Range、filesystem/OPFS 持久化、进程崩溃恢复、Chunk Plan 发布者签名、Merkle proof、多文件 bundle 与大模型性能尚未证明。

## Crash-Safe Persistent Artifact Cache

实验 029 把 027/028 的 committed、staging 和 resume 状态映射到真实 filesystem。新增 `PersistentArtifactStore`，loader 只读取 `committed/`；staging、resume 与 atomic-write temp 始终非执行。commit 使用 write + flush + `fsync(file)` + `os.replace()` + directory fsync，resume chunk 也只有在自己的 temp fsync 后完成 atomic rename 才进入可信 checkpoint。重启会清理 staging/orphan temp，并验证 resume binding 的 canonical identity 与 chunk 序列。

冻结边界中 direct-file/offset persistence 在 8/8 对抗场景违反崩溃一致性不变量；crash-safe store 降为 0/8，2/2 正向控制保持可用。9/9 运行时场景通过，其中 5/5 使用子进程 `os._exit(91)` 在真实持久化边界硬退出；不执行场景 loader 调用为 0，进程死亡后 verified chunk 复用 2/2，最终 staging/resume 残留均为 0；200 项单元测试通过。详见 [实验 029](docs/experiment-029-crash-safe-persistent-artifact-cache.md)。

029 证明的是受测 filesystem 上的单 artifact crash-safe publication/recovery 原型，不等于所有 OS/filesystem 的掉电形式化保证；真实 HTTP Range/ETag 已由 030 覆盖，POSIX 本地 filesystem 的跨线程/跨进程 acquisition single-flight 已由 031 覆盖；OPFS/Web Locks、Windows/网络文件系统、多文件 bundle transaction、publisher signature 和多 GB 模型性能仍未证明。

## 关系验证的边界

`relation_claim` 当前只验证受控肯定陈述，例如 `A最便宜（响应140毫秒，价格0.02元）；B最快（响应80毫秒，价格0.05元）。`。实体限单个大写字母，可带“方案”；指标、关系词与括号中的数值单位采用受支持词表。未支持的自由叙述会返回“关系未验证”并触发有限重试，即使其实际含义可能正确。

`relation_claim` 只检查成稿是否采用受控肯定陈述；其早期验证边界见 [实验 015](docs/experiment-015-verifier-soundness.md)。确定性比较路径还会用 `tool.relations` 在生成前从类型化证据证明关系。结果分为支持、矛盾和无法判定；矛盾或无法判定会在调用写作能力前停止。生成后由 `relations_grounded` 复核成稿实际声明的全部关系。

确定性比较编译路径使用 `entity_metrics_grounded` 检查实体、指标、单位与数值绑定，支持毫秒/秒换算，并区分普通金额与每次金额。要求保留全部数量时还检查指标齐全；不能解析的表达会被拒绝。绑定研究见 [实验 016](docs/experiment-016-entity-metric-binding.md)。

当关系已获证据支持，而且受控候选能通过完整契约时，`tool.comparison_text` 直接生成最终比较文本，不调用模型。超出受控格式或存在额外写作约束时仍使用 `model.text`。关系证明、控制依赖污染和确定性成稿实验见 [实验 017](docs/experiment-017-relation-proof-and-deterministic-rendering.md)。

## HTTP Range / ETag 内容身份边界

实验 030 将 028/029 的 range factory 替换为真实本地 HTTP 请求。续传 offset>0 必须收到合法 `206 Partial Content`，`Content-Range` start/total 必须与请求 offset 和 ArtifactDescriptor 大小一致；客户端请求 `Accept-Encoding: identity` 并拒绝会改变字节表示的编码。已有 strong ETag 时使用 `If-Range` 做传输连续性检查，但 ETag 不授予信任：即使服务器复用同一个 ETag，错误 bytes 仍由 chunk SHA-256 和最终 whole-artifact SHA-256 拒绝。8/8 naive HTTP 对抗场景降为 0/8，2/2 正向控制保持可用；8/8 runtime 场景通过，non-execution loader calls=0；210 项单元测试通过。详见 [实验 030](docs/experiment-030-http-range-etag-content-identity.md)。

## 并发 Acquisition / Single-Flight

实验 031 在 030 的真实 HTTP acquisition 外增加 content-keyed 并发协调。同一个 `artifact_id + SHA-256 + size` 的多个线程/进程只允许一个 requester 打开 source；等待者取得 lease 后必须再次检查 committed cache，leader 已成功发布时直接复用，leader 失败或 `os._exit()` 时才由 follower 接管。锁文件只是 rendezvous inode，实际所有权来自 POSIX `flock`，因此残留文件不会形成可信 stale lock。

031 还发现并修复了 029 recovery 与 live concurrency 的组合问题：另一个进程启动时不能把仍受 acquisition lease 保护的 staging/commit temp 当成 crash orphan 删除。冻结对抗集中，无协调路径 8/8 违反 single-flight/并发一致性不变量；加固后 0/8，2/2 正向控制保持可用；9/9 runtime 场景通过，222 项单元测试全部通过。详见 [实验 031](docs/experiment-031-concurrent-acquisition-single-flight.md)。

## Multi-Artifact Bundle 原子发布

实验 032 澄清了一个边界：026 的 `ImplementationManifest` 已经绑定多个 artifact 的精确 SHA-256，因此错误版本组合本身早已不能越过 manifest 执行。032 新解决的是 rollout atomicity：多文件 acquisition 可以逐个填充 content-addressed cache，但只有完整 artifact set 全部验证后，才写 durable Bundle Receipt 并用 atomic active-generation pointer 一次性发布整个 implementation generation。失败更新可以复用已缓存的新 artifact，却不会提前切换 active generation；active pointer / generation receipt 被篡改也不会获得 publication authority。冻结边界从 8/8 bundle atomicity violation 降为 0/8，2/2 正向控制保持可用；9/9 runtime 场景通过，hard crash 在 active replace 前后分别保持旧 generation / 完整新 generation；全项目 232 项测试通过。详见 [实验 032](docs/experiment-032-multi-artifact-bundle-atomic-transaction.md)。

## Publisher Identity / Signed Manifest Chain

实验 033 在 021–032 的 SHA-256 内容绑定之上新增独立 publisher authority。`SignedDigestEnvelope` 使用 domain-separated canonical payload 与 Ed25519 detached signature，分别签署 Capability Manifest digest 和 Implementation Manifest digest；`PublisherTrustStore` 显式安装 publisher public key，并在每次 execution 前重新检查 key trust/revocation。签名验证发生在 acquisition、bundle publication 与 loader 之前，所以本地已有完整 cache 或 active generation 不能绕过后来发生的 key revocation。

当前 033 policy 要求 Capability 和 Implementation 属于同一 `publisher_id`，但允许使用同 publisher 的不同 trusted `key_id` 完成 key rotation。冻结审计中 content-only legacy boundary 对 8/8 publisher 对抗样例错误放行，Ed25519 chain 后为 0/8，2/2 正向控制保持可用；9/9 runtime 场景通过，6 个 pre-loader reject 场景 loader 调用总数为 0，active-cache 后 key revocation 1/1 被阻断，不可信 primary 到可信 fallback 1/1 成功。详见 [实验 033](docs/experiment-033-publisher-identity-signed-manifest-chain.md)。

033 尚未解决 signed-manifest rollback/freshness、delegated third-party publisher、key expiry、transparency log 或 OS/browser trust-store provisioning；一个旧但仍由 trusted key 正确签名的 manifest 目前仍是密码学有效对象。

## Signed Release Freshness / Anti-Rollback

实验 034 在 033 的 publisher identity 之上增加独立 signed release epoch。`SignedReleaseEnvelope` 绑定 stable release scope、implementation id、monotonic epoch 与 Capability/Implementation digest；运行时对每个 publisher+scope 持久化最高安全 `ReleaseFloor`。旧但仍有合法 Ed25519 签名的 release 在 floor 提升后也不能再次获得执行权；key rotation 不会重置 floor，同 epoch 不同 implementation digest 被视为 equivocation。

持久化 freshness 使用 `pending → bundle active generation → floor` 两阶段恢复：如果进程在 active pointer 已切换但 floor 尚未写完时硬退出，重启根据 active implementation digest 自动 finalize floor；如果新 bundle 从未 active，则 pending 被丢弃，不会因一次失败更新提前封死当前版本。冻结边界从 8/8 signature-only rollback/freshness 对抗样例错误放行降为 0/8，2/2 正向控制保持可用；9/9 runtime 场景通过，`os._exit(95)` crash recovery 与 failed-future-release floor preservation 均命中。详见 [实验 034](docs/experiment-034-signed-release-freshness-anti-rollback.md)。

## Real Neural Capability Execution

实验 035 将项目从“安全分发/执行骨架”推进到第一次真实神经执行。新增 `neural.sentiment.classify` 抽象能力与 `vdnc.mlp-text-classifier/v1` trusted loader；具体 implementation 只注册 Artifact Descriptor，不预装模型 bytes。空 cache 的第一次 capability request 会经真实 localhost HTTP 自动取得 model + tokenizer，继续经过 026–034 的 artifact identity、persistent cache、bundle publication、publisher signature 与 release freshness，再对学习得到的权重执行真正的 MLP matrix/tanh forward pass。

冻结的 8 个 held-out 文本得到 8/8 正确，neural inference 8/8；冷启动总共只有 model/tokenizer 2 次 HTTP 与 2 次 artifact commit，随后 warm request 额外 HTTP 为 0。重新构造 registry 后即使不再配置 source，也能从 persistent cache 离线执行；缓存模型被篡改且无 source 时在 neural loader 前以 `artifact_integrity_failed` 停止，有 source 时只重新获取损坏 artifact；publisher key 被撤销后，即使模型已缓存也不会执行。全程外部 AI API 调用为 0。详见 [实验 035](docs/experiment-035-real-neural-capability-execution.md)。

035 的 reference model 是为了证明执行路径而设计的小型 learned MLP，不是质量 benchmark，也不是标准 LLM runtime。下一阶段将接入标准公开 pretrained model format/runtime（如 safetensors/GGUF/ONNX 中适合当前宿主环境的一条路径），验证同一 VNC-VM 链在真正 Transformer 模型上的执行。


### Experiment 036 — Public Pretrained Transformer Integration

实验 036 将 035 的自定义 tiny MLP 升级到标准公开 pretrained Transformer checkpoint。新增 `neural.transformer.probe` contract 与 `vdnc.bert-tiny-safetensors-probe/v1` trusted loader；reference implementation 绑定公开 BERT-Tiny safetensors 的精确 SHA-256 与 17,547,912-byte content identity，cold cache 时由 VNC-VM 自己经 HTTP 获取，随后对 verified snapshot 执行完整的 2-layer / 2-head BERT encoder forward，并把最终 `[CLS]` 128 维隐藏向量压成 SHA-256 fingerprint。

为避免把 tokenizer 问题混入 Transformer runtime 证明，本实验输入先使用 token IDs；自然语言 tokenizer integration 留给下一阶段。开发环境由于外部模型主机 DNS 受限，已经用 BERT-Tiny-shaped safetensors 做了同一 VNC 路径的 cold-acquire / offline-restart 本地端到端测试；公开 checkpoint 的真实网络 acquisition 由 `python3 -m experiments.reproduce_experiment_036` 在正常联网宿主上复现。详见 [实验 036](docs/experiment-036-public-pretrained-transformer.md)。

macOS Python.org 安装若出现 `CERTIFICATE_VERIFY_FAILED`，036 不会关闭 TLS 验证；HTTP 层会显式加载 `certifi` CA bundle。安装/更新依赖：`python3 -m pip install -U certifi`；也可运行 `/Applications/Python 3.14/Install Certificates.command`。企业 TLS 代理使用 `VDNC_CA_BUNDLE=/path/to/ca.pem`。


### Experiment 037 — Transparent Natural-Language Tokenizer Bundle

实验 037 将 036 仍然暴露给应用的 BERT `token_ids` 从 capability boundary 移除。新增 `neural.transformer.text-probe`，Implementation Manifest 同时绑定 public BERT-Tiny safetensors 与标准 BERT uncased WordPiece `vocab.txt`；trusted loader 直接从两个 verified snapshots 完成 basic tokenization + greedy WordPiece + `[CLS]/[SEP]` 注入，再进入 036 已验证的两层 BERT forward。应用只提交自然语言 `text`，不需要知道 vocabulary、special-token IDs 或模型专用 tokenizer。

标准句 `Hello, world! How are you today?` 在冻结 tokenizer check 中映射为 `[101,7592,1010,2088,999,2129,2024,2017,2651,1029,102]`。本地 synthetic bundle 已覆盖 cold model+vocab acquisition、offline restart、vocab tamper、uncased/accent normalization 与 overlength fail-closed；全项目 274 项测试通过。公网 reproduction 入口为 `python3 -m experiments.reproduce_experiment_037`，需要在正常联网宿主确认 model+vocab 两个真实公共 artifact 的 cold acquisition 后再冻结公网结果。详见 [实验 037](docs/experiment-037-transparent-natural-language-tokenizer-bundle.md)。

### Experiment 038 — Capability Resolver / Model-Independent Invocation

实验 038 去掉 036/037 仍然残留在应用侧的 concrete implementation id。应用现在只声明抽象 `neural.transformer.text-probe` Capability Manifest 和自然语言输入；`CapabilityResolver` 从 registry 中发现候选 implementation，并在执行前检查 exact Capability Manifest binding、publisher trust/revocation、signed-release freshness、loader availability 和 artifact cache/acquisition 状态。第一版排序只使用可验证本地事实：verified cache > repairable cache > acquirable，随后按绑定 artifact 总字节数与稳定 implementation id 确定顺序，不接受未签名 quality/performance 元数据作为选择权。

冻结对抗集里 implementation-centric / naive discovery 边界对 8/8 场景违反解析不变量；trust-aware resolver 后为 0/8，2/2 正向控制保持可用。9/9 runtime 场景通过，可信过滤 4/4、自动 implementation fallback 1/1、没有合格候选时 loader 调用为 0；全项目 284 项测试通过。应用侧测试任务的 `implementation_manifests` 和 `fallback_capabilities` 都为空。可选 `python3 -m experiments.reproduce_experiment_038 --public` 会把 037 的真实 BERT-Tiny + vocab 路径放到抽象 capability resolver 后面，并加入同 capability 的未受信 decoy，验证真实模型路径也不需要应用命名模型。详见 [实验 038](docs/experiment-038-capability-resolver-model-independent-invocation.md)。

### Experiment 039 — Device / Resource-Aware Capability Resolution

实验 039 在 038 的 model-independent resolver 后增加设备资源 admission。应用仍只声明抽象 capability，不声明模型。每个参与资源调度的 concrete implementation 额外绑定 `ResourceProfile`，其中包含 exact `ImplementationManifest` digest、当前 signed release epoch、最低 RAM/空闲磁盘/CPU threads、required accelerators 和 supported architectures；Resource Profile 使用与 implementation 相同 publisher namespace 的 Ed25519 detached signature，并要求 `release_epoch` 与当前 anti-rollback release 一致，因此未签名、被改写、跨 implementation 重绑定或旧 release 的资源声明都不能影响选择权。

Resolver 将本地 `DeviceProfile` 与签名资源要求比较，不兼容 candidate 在 acquisition/loader 前被排除；默认本机 probe 记录 RAM、free disk、CPU threads、architecture，并在可用时通过本地 PyTorch 探测 CUDA/MPS。资源状态在 concrete execution 前再次检查，避免 resolution 后资源变化形成 TOCTOU。冻结边界中 resource-unaware resolver 对 9/9 设备/资源对抗场景做出错误解析，039 后为 0/9，2/2 正向控制不误拒绝；11/11 runtime 场景通过，RAM/GPU/architecture/CPU/disk 自动降级 5/5，signed resource filtering 8/8，两个应在 loader 前停止的场景 loader calls=0；全项目 295 项测试通过。详见 [实验 039](docs/experiment-039-device-resource-aware-capability-resolution.md)。

039 只证明“正确执行受信 resource contract”，不证明 publisher 声明的 RAM/VRAM 需求就是真实峰值。实际资源测量、VRAM/accelerator quota、并发预算、性能/质量调度需要后续实验独立证明。


### Experiment 040 — Measured Runtime Budget Enforcement

实验 040 补上 039 尚未证明的“实际运行是否兑现资源声明”。039 的 `ResourceProfile` 继续负责设备 admission；040 新增与 exact Implementation Manifest + 当前 signed release epoch 绑定的 `RuntimeBudgetProfile`，由同一 publisher namespace 的 Ed25519 key 签名，定义最大 peak RSS delta、wall time 和 process CPU time。运行时使用本地 `ProcessRuntimeObserver` 测量 loader 的真实执行，测得超预算时即使 loader 已返回结果，也会在 Schema/verifier/capability grant 前拒绝，并可切换到下一条可信 implementation。

冻结边界中只信 signed ResourceProfile、但不做实际测量的 039-style boundary 对 8/8 runtime-budget 对抗场景错误放行；040 后为 0/8，2/2 正向控制不误拒绝。9/9 runtime 场景通过，4/4 real process measurements 命中，RSS/wall/CPU 三类真实超预算 3/3 被阻断，超预算 primary 自动 fallback 1/1；measurement backend 不可用时 fail-closed 且 loader calls=0。全项目 306 项测试通过。RSS 真实性回归在 fresh child process 中执行，避免长生命周期 Python allocator 复用已驻留页导致 RSS-delta 测试漂移。详见 [实验 040](docs/experiment-040-measured-runtime-budget-enforcement.md)。

040 仍是“测量后否决 capability grant”，不是 OS 级硬 sandbox：当前不会在越限瞬间强杀同进程 loader，也没有证明 GPU/VRAM、WebGPU/WebNN、并发总预算或 cgroup/Job Object/worker isolation。

### Experiment 041 — Isolated Neural Worker / Supervised Hard Containment

实验 041 将 040 的“同进程测量后否决”升级为 fresh subprocess worker。对需要隔离的 implementation，host 在 publisher/release/resource/runtime-budget/artifact/bundle 全部验证后，把 verified snapshots 放入私有临时 workspace；worker 重新验证 descriptor/hash，报告 ready 并等待 start gate。host 取得 child RSS/CPU baseline 后才开始计时，随后以 `psutil` 监控 RSS delta、wall time 和 CPU time，越过 signed `RuntimeBudgetProfile` 时直接终止 worker。worker 的结果只通过 JSON 协议返回，host 不反序列化来自 child 的 pickle。

冻结对照中，040-style 同进程/post-hoc 边界在 8/8 containment 对抗场景违反不变量；fresh subprocess + supervisor 后为 0/8，2/2 正向控制不误拒绝。10/10 runtime 场景通过：memory/wall/CPU 硬终止 3/3，hard exit/exception containment 2/2，primary worker 失败后的可信 fallback 2/2，worker 状态不污染 host 1/1，worker 被杀后 host 继续执行 1/1；另外 035 的真实 learned MLP loader 已在 fresh worker 内完成神经前向。全项目 316 项测试通过。详见 [实验 041](docs/experiment-041-isolated-neural-worker-hard-containment.md)。

041 是 supervisor-driven kill boundary，不等于 OS sandbox/cgroup：采样间隔内仍可能瞬时越限，worker 仍继承用户级 filesystem/network 权限，GPU/VRAM 与平台 sandbox 尚未覆盖，多 GB 模型的零拷贝 read-only handoff 也尚未实现。

### Experiment 042 — Read-Only Zero-Copy Artifact Handoff + Worker I/O Confinement

实验 042 解决 041 的两个部署缺口：fresh worker 不再把 persistent artifact 整份复制到 private temp，而是通过 `PersistentArtifactStore.file_snapshot()` 对 committed 文件做流式 size/SHA-256 验证，并把 path + device/inode/size 绑定交给 worker；child 再次验证同一文件身份后，由 `vdnc.mmap-io-probe/v1` 通过 read-only mmap 消费。因此完整 VNC-VM 路径的 `copied_artifact_bytes=0`。与此同时，worker 在 loader 执行前安装 default-deny Python audit I/O policy：只允许 exact verified artifact 的读、Python runtime/library 读以及 private scratch/control 读写，任意 host file 读写/删除/建目录、artifact mutation、socket 与 subprocess 均 fail-closed 为 `isolated_worker_io_denied`。

冻结边界从 041-style worker handoff/unrestricted Python I/O 的 8/8 violation 降为 0/8，2/2 正向控制保持可用；11/11 runtime 场景通过，7/7 arbitrary I/O 阻断，handoff inode/path replacement 1/1 在 loader 前拒绝，I/O denial 后 host 仍可继续执行安全 worker。全项目 327 项测试通过。Python audit hook 不是完整 OS sandbox；native syscall/macOS Sandbox/Linux seccomp/Landlock/Windows AppContainer 等仍属于后续平台专用边界。详见 [实验 042](docs/experiment-042-read-only-zero-copy-worker-io-confinement.md)。


## Platform OS Sandbox + Authenticated Cache Attestation（Experiment 043）

实验 043 把 042 的 trusted-Python audit-hook confinement 推进到 platform kernel boundary，并增加大 artifact 的 authenticated warm-cache fast path。Reference Linux backend 使用 unprivileged user/mount/network namespaces + synthetic chroot + read-only artifact bind mount + `PR_SET_NO_NEW_PRIVS`；因此能够阻止 `ctypes/libc` 直接发起的 host read/write、committed-artifact mutation、network connect 与 process exec，而 private scratch 仍保持可写。

为避免每次 worker 启动都对 4–20GB artifact 做 host+worker 双重 whole-file rehash，`PersistentArtifactStore` 可选启用本地 HMAC cache attestation。第一次 full hash 后 attestation 绑定 exact ArtifactDescriptor 与 device/inode/size/mtime/ctime；warm hit 时 host 不重复 whole-file hash，attested worker 只重检 exact file identity/freshness tuple。MAC 伪造、record rebound、metadata drift 或 content tamper 均触发 full-hash fallback，错误 bytes 仍由 ArtifactDescriptor fail-closed。冻结边界为 legacy 9/9 unsafe → hardened 0/9、0/2 false reject；12/12 runtime、native syscall kernel denial 5/5、attestation 4/4；全项目采用两个 fresh-process test batch 得到 141/141 + 196/196 = 337/337 tests 通过。详见 [实验 043](docs/experiment-043-platform-os-sandbox-cache-attestation.md)。

当前 macOS backend 是 `darwin-seatbelt-experimental` research adapter，必须在目标 Mac 复现后才能宣布该平台冻结；生产 macOS 目标是签名 App Sandbox helper。Windows AppContainer/Job Object backend 尚未实现。Cache attestation 是 trusted-host 下的性能优化，不抵抗拥有 host key/root/admin/raw-disk 权限的攻击者。


## Real Native Inference Runtime Inside OS Sandbox（Experiment 044）

实验 044 将 043 的 kernel sandbox 从 native syscall probe 推进到真实 neural inference engine。Reference implementation 使用真实 TorchScript 二进制模型并由 LibTorch CPU runtime 在 fresh worker 中执行；模型仍经 publisher/release/artifact/bundle/resource/runtime-budget/cache-attestation 链授权，worker 使用 zero-copy file handoff，平台 sandbox 激活后再由 `torch.jit.load()` 读取只读模型并完成 native forward。

冻结边界中 naive native-runtime integration 对 8/8 对抗场景违反新不变量；OS-sandboxed path 后为 0/8，2/2 正向控制不误拒绝。12/12 runtime 场景通过，real native inference 2/2、native syscall kernel denial 5/5、zero-copy 1/1、attested warm worker rehash elision 1/1、host survival 1/1、tampered artifact pre-worker rejection 1/1；全项目验证为 141/141 + 196/196 + 10/10 = 347/347；044 的 10 个 targeted tests 在 reproduction 中各自使用 fresh Python process，避免共享 LibTorch/sandbox 生命周期。详见 [实验 044](docs/experiment-044-native-runtime-inside-os-sandbox.md)。

TorchScript 在当前 PyTorch 2.10 中已给出 deprecated 警告，因此 044 只把它作为真实 LibTorch/C++ engine 的 reference backend，不把 TorchScript 定为生产 runtime。下一阶段应使用 ONNX Runtime / ExecuTorch 或 llama.cpp 重复同一 sandbox/attestation 链。

### Experiment 045 — Native Backend/Format Equivalence + Automatic Fallback

实验 045 将 044 的单一 TorchScript reference backend 扩展为两个 separately packaged native model paths：TorchScript/LibTorch 与 `torch.export`/ATen。两份 artifact 来自同一冻结 4→6→2 neural network 权重，并使用相同输入归一化与 canonical float32 fingerprint。应用不再命名任一 backend，只请求抽象 `neural.transformer.probe`；Capability Resolver 根据 loader availability、verified cache/acquisition state、publisher/release/resource/budget 等已有可信事实选择 concrete implementation，并在首选 backend loader/artifact/source 失败时自动切换。

冻结边界为 backend-specific legacy 8/8 portability/fallback failures → abstract resolver 0/8、0/2 false reject；10/10 runtime 场景通过，TorchScript/`torch.export` native controls 2/2，canonical equivalence probes 2/2，automatic backend selection/fallback 4/4，无可用 backend 时在 worker 前 fail-closed。`torch.export` 的 PT2 serializer 存在 lazy imports；045 不扩大 OS sandbox 权限，而是在 sandbox closure 前用 loader-owned trusted tiny ExportedProgram 预热 runtime code，application-supplied artifact 仍只在 kernel sandbox 激活后解析。全项目验证为 357/357 tests。详见 [实验 045](docs/experiment-045-native-backend-equivalence.md)。

045 的两个 backend 仍属于同一个 PyTorch/ATen runtime family，因此不能被描述为独立 engine-family portability。下一步应使用 ONNX Runtime、ExecuTorch 或 llama.cpp 中至少一个独立 runtime 重复同一 capability/sandbox/attestation 链。

## Experiment 046 — Independent Engine-Family Execution

Experiment 046 goes beyond Experiment 045's two PyTorch-family model paths. The same abstract `neural.transformer.probe` capability is now implemented by (1) `torch.export`/ATen and (2) a standalone C/libm engine consuming an independent 200-byte float32 weight artifact. The C runtime is trusted loader-owned native code preloaded before sandbox closure; the model itself is opened by C only after the Experiment-043 kernel sandbox is active.

The frozen boundary is 8/8 portability failures for engine-specific invocation versus 0/8 after abstract capability resolution, with 0/2 positive-control false rejects. Runtime is 10/10: both independent engines execute real native inference, two probes satisfy ≤1e-6 raw numeric equivalence and identical backend-neutral capability digests, automatic engine selection/fallback is 4/4, an untrusted independent engine is filtered 1/1, and no-engine availability fails before worker start 1/1. Regression is 367/367. See [Experiment 046](docs/experiment-046-independent-engine-family.md).

This is an architecture-level independent-engine proof, not yet a production ONNX/GGUF claim. A standard third-party engine is the next validation target.

## Experiment 047 — ONNX Runtime Third-Party Engine Proof (frozen)

Experiment 047 replaces Experiment 046's research-only standalone-C alternate with a real third-party engine target: ONNX Runtime `CPUExecutionProvider`. The same frozen 4→6→2 semantics are packaged as a standard 529-byte ONNX `ModelProto` (IR 8, opset 18, `MatMul → Add → Tanh → MatMul → Add`) and as the existing `torch.export` artifact. Applications still request only `neural.transformer.probe`.

The target Mac reproduced the real engine path with Python 3.14.6, PyTorch 2.12.1 and ONNX Runtime 1.30.0. `darwin-seatbelt-experimental` reported `available=True` / `kernel_enforced=True`; the frozen boundary was legacy 8/8 failures → hardened 0/8 with 0/2 false rejects, runtime 10/10, native engine controls 2/2, PyTorch↔ONNX numeric equivalence 2/2, automatic selection/fallback 5/5, untrusted-engine filtering 1/1, pre-worker rejection 1/1, external AI API 0, and 11/11 targeted tests. See [Experiment 047](docs/experiment-047-onnxruntime-third-party-engine.md).

## Experiment 048 — Browser Zero-Click Model Acquisition + OPFS + ONNX Runtime Web (candidate)

Experiment 048 moves the same exact ONNX artifact into a real browser deployment path. A Chromium page uses WebCrypto to verify the pinned model size/SHA-256, persists only verified bytes in the Origin Private File System (OPFS), and runs inference locally with `onnxruntime-web` 1.29.0 through the WebAssembly execution provider. The application contains no remote AI inference endpoint and never asks the user to choose a model file.

The enforcement target is a cold automatic model fetch followed by browser-restart warm inference with zero further model requests, including when the source is unavailable; corrupt cache must repair only from valid bytes, while corrupt/truncated/unavailable bytes must fail before inference. The development container can validate the deterministic boundary/static pieces but its Chromium is policy-blocked from localhost navigation, so the real OPFS/ORT-Web run remains a target-Mac gate. Reproduce with:

```bash
python3 -m pip install -r requirements-048.txt
npm install --prefix browser/experiment048
python3 -m experiments.reproduce_experiment_048
```

See [Experiment 048](docs/experiment-048-browser-opfs-onnxruntime-web.md).

## Experiment 049 — Verification-Driven Native Capability Discovery / Negotiation (candidate)

Experiment 049 moves the project from engine/model virtualization toward the actual VDNC-VM objective. Applications request an abstract `neural.text.generate` contract and never name Apple, Chrome, Gemini, WebNN, ONNX, PyTorch, or a cloud provider. Trusted platform adapters produce live observations; a fresh nonce and execution challenge are content-bound into a VM `NativeCapabilityAttestation`. Only verified candidates enter negotiation, and the application receives an opaque binding handle rather than model identity.

The deterministic boundary reproduces 8/8 failures for provider-specific/self-declared integration and 0/8 for the verification-driven boundary with 0/2 false rejects. The 12-case enforcement suite is 12/12 in the development container. A target Mac harness probes Chrome `LanguageModel` + WebNN and Apple `SystemLanguageModel`; a platform model that is merely `downloadable` is not treated as ready. See [Experiment 049](docs/experiment-049-native-capability-discovery-attestation-negotiation.md).

## Experiment 050 — Cross-Platform Capability Portability / Provider Churn (candidate)

Experiment 050 moves the VDNC-VM boundary above individual native providers. The application submits one provider/OS/model-blind capability request and receives only a provider-blind `PortableCapabilityLease`; platform/provider identity stays inside VM audit/execution state. Deterministic enforcement reproduces 8/8 failures for OS/provider-coupled application integration and 0/8 for the portable boundary with 0/2 false rejects. The 18-case portability suite is 18/18, including semantic-attestation binding, host scoping, provider-identity leak rejection, pre-execution rejection, and a Windows Phi Silica -> Aion Instruct provider-replacement fixture under the same contract. Live cross-platform proof is deliberately not claimed until at least two distinct OS-family host records pass the same contract digest and semantic profile. See [Experiment 050](docs/experiment-050-cross-platform-capability-portability.md).

### Experiment 050 R3 correction
R3 keeps the successful Chrome live path from R2 and replaces the Apple baseline with a dedicated minimum-surface probe. SDK module absence, OS-version ineligibility, model unavailability, structured-API compile failure, and semantic failure are now distinct evidence states. See `docs/experiment-050-r3-apple-probe-correction.md`.

## Experiment 051 — Capability ISA / Neural Bytecode
Experiment 051 introduces a provider-blind neural capability instruction set (`cap.bind`, `cap.invoke`, `cap.verify`, `ret`). Opaque capability leases are host-injected and cannot be serialized into bytecode; provider/model/API identity is VM-internal. See `docs/experiment-051-capability-isa-neural-bytecode.md`.


## Experiment 052 — Verification-Gated Neural Dataflow
Experiment 052 extends the Capability ISA to `vdnc-cap-isa/0.2` with taint-safe register references. Neural outputs are `raw` until `cap.verify`; only `verified` values may flow into a downstream `cap.invoke` or relational verification rule. The canonical two-stage program verifies Stage 1, injects its verified object into Stage 2, then verifies Stage 2 relationally against Stage 1 before return. Public execution evidence includes provider-blind program, verification-chain and execution-graph digests. See `docs/experiment-052-verification-gated-dataflow.md`.

### Experiment 052 R1 — Isolated Capability Sessions
The first target-Mac 052 live run exposed `UnknownError: kErrorUnknown` while the original adapter mapped both logical capability leases to a single Chrome `LanguageModel` session. R1 corrects that runtime boundary without changing the v0.2 bytecode: producer and consumer receive independent cloned sessions, the privileged adapter dispatches by capability lease identity, both sessions are prepared before the browser is forced offline, and stage-specific diagnostics are retained on failure. Deterministic results remain 8/8 legacy failures → 0/8 hardened, 21/21 enforcement; 15/15 052 R1 tests and 46/46 050–052 core tests pass. A new target-host live pass is still required.

### Experiment 052 R2 — Execution-Readiness-Attested Composition (frozen)

R2 replaces creation-level readiness with an offline schema-constrained semantic challenge, creates producer and consumer sessions independently, and keeps the canonical bytecode unchanged. The target Apple Silicon Mac passed the readiness challenge and then executed exactly two offline browser-context invocations in `producer`, `consumer` order. The verified output is `{"result": 7}`; the public result is provider-free; no external page request or external AI API call was observed. Deterministic enforcement remains 21/21 and the full regression is 450/450 with one expected conditional skip. Experiment 052 is frozen for one-host, two-stage, verification-gated local neural composition; packet-level isolation and cross-OS portability remain outside this claim. See [Experiment 052](docs/experiment-052-verification-gated-dataflow.md).

## Experiment 053 — Verification-Gated Branch Join (frozen)

Experiment 053 extends the Capability ISA to `vdnc-cap-isa/0.3` with `cap.join`. A join accepts only distinct direct references to `verified` registers, so a RAW, missing, forward, duplicated or malformed branch cannot enter fan-in. When a branch fails verification, the VM stops before the join and consumer while returning provider-blind partial graph, verification-chain and successful-register digests; the failed RAW value is not serialized. A relational `field_sum_refs` rule binds the consumer result to both verified branch values.

The deterministic boundary moves from 8/8 adversarial failures in a register-presence baseline to 0/8 with 0/2 false rejects; enforcement passes 22/22. On the target Apple Silicon Mac, Chrome 152.0.7977.84 passed an offline readiness challenge and three independent sessions executed `left`, `right`, `consumer` while the browser context was offline, returning `3 + 4 = 7`; no external page request or external AI API call was observed. Full regression passes 464/464 with one expected conditional skip. The claim covers sequential branching DAG execution; it does not claim parallel scheduling or packet-level isolation. See [Experiment 053](docs/experiment-053-verified-branch-join.md).

## Experiment 054 — Atomic Parallel Neural Branch Groups (frozen)

Experiment 054 extends the Capability ISA to `vdnc-cap-isa/0.4` with `cap.parallel`. Independent branches resolve requests from one pre-group VERIFIED snapshot and run concurrently, but their RAW and VERIFIED destinations commit only if every branch invokes and verifies successfully. Any branch failure commits none of the group and blocks downstream join/consumer execution. Public graph and verification evidence is serialized in declaration order and remains identical when wall-clock completion order reverses.

The deterministic boundary moves from 8/8 adversarial failures in a partial-publication baseline to 0/8 with 0/2 false rejects; enforcement passes 23/23. On the target Apple Silicon Mac, Chrome 152.0.7977.84 used three independent sessions, observed two simultaneous in-flight branch prompts, then invoked the consumer only after verified atomic commit. All three calls ran with the browser context offline and returned `3 + 4 = 7`; external page requests and external AI API calls were zero. Full regression passes 477/477 with one expected conditional skip. The result does not claim simultaneous hardware execution or hard cancellation. See [Experiment 054](docs/experiment-054-atomic-parallel-branches.md).

## Experiment 055 — Deadline-Fenced Parallel Groups (frozen)

Experiment 055 extends the Capability ISA to `vdnc-cap-isa/0.5` with `cap.parallel.deadline`. A timed-out group commits none of its branch destinations, including siblings that finished on time. Generic late futures cannot re-enter sealed VM state; deadline-aware adapters must return the current random fence token and a consistent declared-branch outcome. Stale tokens and contradictory output/timeout reports fail closed.

The deterministic boundary moves from 8/8 adversarial failures to 0/8 with 0/2 false rejects; enforcement passes 22/22. The target Chrome positive path executed the verified parallel sum under a 120-second deadline. A separate 1ms forced-timeout control caused both real platform prompt promises to reject through AbortSignal in 5.59ms, committed zero verified registers and invoked the consumer zero times. All probes ran with the browser context offline; external page requests and external AI API calls were zero. Full regression passes 489/489 with one expected skip. Promise rejection does not prove immediate termination of every underlying service computation. See [Experiment 055](docs/experiment-055-deadline-fenced-parallel-groups.md).

## Experiment 056 — Unified Native / Signed-Managed Capability Binding (frozen)

Experiment 056 connects the two previously separate execution paths. `cap.bind` can now ask a trusted host resolver for a lease instead of requiring the application to inject one. The host verifies a local native candidate and, when needed, resolves a publisher-authorized managed implementation, verifies signed semantic evidence bound to the exact capability and implementation manifests, acquires exact artifact bytes, and executes through the existing registry boundaries. The same provider/model/backend-free bytecode and public evidence are used for both routes.

The boundary moves from 8/8 adversarial failures to 0/8 with 0/2 false rejects; enforcement passes 26/26, the related suite passes 53/53, and full regression passes 506/506 with one expected skip. The canonical native and managed controls share program digest `55d615e35f72b722c62cfd631b97dc0a15919811f6e3001a756937bf72774353` and execution graph digest `4f60144fbb790c9bde6f869766f63a8f598f9780467eb01b659296b60134be6c`. This is a deterministic architectural bridge; the next gate is one target-host run switching between a real native adapter and the exact signed ONNX sandbox path. See [Experiment 056](docs/experiment-056-unified-native-managed-capability-binding.md).

## Experiment 057 — Real ONNX Runtime Through the Unified Lease (frozen)

Experiment 057 drives the unified `cap.bind` path through the real signed Experiment 047 ONNX model. On the target Mac, an empty persistent cache triggers one verified local-source acquisition and one commit; ONNX Runtime executes one inference inside `darwin-seatbelt-experimental`. A rebuilt VM with no artifact source runs the unchanged bytecode from the authenticated cache with zero acquisition. Cold and warm outputs and provider-blind execution graph digests match. Six targeted tests and 512/512 full-regression tests pass, with one expected skip; external AI API calls remain zero. This proves the real managed route through the unified lease. Live switching to a platform-native route with the same semantics remains the next gate. See [Experiment 057](docs/experiment-057-real-onnx-unified-lease.md).

## Experiment 058 — Live Same-Semantics Native / Managed Switching (frozen)

Experiment 058 tests a shared `neural.sentiment.classify` contract on the target Mac. Chrome's local `LanguageModel` passed two offline readiness controls and classified eight frozen phrases 8/8; the signed Experiment 035 learned MLP independently classified the same phrases 8/8 after automatic local HTTP acquisition of its exact model and tokenizer artifacts. For each phrase, both routes used identical provider-free bytecode and produced identical output, execution-graph and verification-chain digests. The Chrome path acquired no managed artifacts; the MLP path acquired and committed two artifacts and performed eight neural forwards. External page requests and AI API calls were zero. Six targeted and 518/518 full-regression tests pass, with one expected skip. This proves empirical interchangeability for this one host and eight-phrase corpus, not general semantic equivalence or cross-OS portability. See [Experiment 058](docs/experiment-058-live-native-managed-semantic-switch.md).

## Experiment 059 — Cross-Route Consensus for Exact-Unseen Inputs (frozen)

Experiment 059 extends the Capability ISA to `vdnc-cap-isa/0.6` with `cap.invoke.consensus`. A RAW output is created only when at least two witnesses from at least two route classes agree by canonical value; two managed implementations remain one route class. The output must still pass `cap.verify` before return. On the target Mac, Chrome's local model and the signed learned MLP agreed on 8/8 complete phrases absent by exact match from both MLP training rows and the prior frozen set. Case-specific expected labels were absent from bytecode and used only for post-hoc scoring. A live corrupted-adapter disagreement and a managed-only control both failed closed; the disagreement committed zero verified registers. Fifteen targeted and 533/533 full-regression tests pass, with one expected skip; external page requests and AI API calls were zero. Agreement reduces route-specific error risk but does not establish truth or independence, so correlated wrong answers remain possible. See [Experiment 059](docs/experiment-059-cross-route-consensus-unknown-inputs.md).

## Experiment 060 — Metamorphic Cross-Route Verification (frozen)

Experiment 060 adds answer-free `equals_ref` and `not_equals_ref` verification rules. A source input and its controlled transformation each require native-plus-signed-managed consensus; the second RAW label commits only when it has the declared relation to the first VERIFIED label. On the target Mac, two paraphrase-invariance and two polarity-reversal programs passed 4/4, with four real route invocations per program and no case-specific expected label in bytecode. A live wrong-relation control executed all four calls but rejected the transformed value. Six targeted and 539/539 full-regression tests pass, with one expected skip; external requests/API calls were zero. The result detects some correlated failures but does not prove label truth or arbitrary paraphrase validity. See [Experiment 060](docs/experiment-060-metamorphic-cross-route-verification.md).

## Experiment 061 — Durable Application Session Boundary (frozen)

Experiment 061 places a crash-safe application session layer above Capability Dataflow execution. Submission is idempotent by exact program digest; state is atomically persisted before and after execution; only a typed VERIFIED VM result can enter a completed public record. A restart converts in-flight work to interrupted, clears any partial result and permits retry. Failures expose a coarse status without exception text or route identity. The end-to-end probe and targeted suite pass 10/10, and full regression passes 549/549 with one expected skip. This is a UI-ready single-process service boundary, not yet authenticated IPC or a packaged desktop App. See [Experiment 061](docs/experiment-061-durable-app-session-boundary.md).

## Experiment 062 — Authenticated Local App IPC (frozen)

Experiment 062 exposes the durable session boundary over a versioned Unix-domain socket for a separate desktop UI process. Same-user peer checks, a 256-bit token, owner-only runtime permissions and a non-blocking writer lock protect the single local daemon. Exact-shape requests support submit/get/run/cancel. Fixed progress phases are persisted, and cooperative cancellation is checked again immediately before VERIFIED result commit. The target-Mac IPC probe passes 6/6, targeted session/IPC tests pass 17/17 and full regression passes 556/556 with one expected skip. This is sufficient for a local UI prototype, but still lacks Keychain storage, launchd lifecycle, hard cancellation and signed App packaging. See [Experiment 062](docs/experiment-062-authenticated-local-app-ipc.md).

## Experiment 063 — Native macOS Technical Preview App (frozen)

Experiment 063 produces a double-clickable arm64 AppKit bundle at `dist/VDNC Preview.app`. The UI accepts a high-level sentiment intent, starts the authenticated local daemon, compiles provider-free Capability ISA inside the trusted service, runs the bundled signed local MLP and displays only a VERIFIED result. The target-Mac native-app probe passes 6/6, preview tests pass 4/4 and full regression passes 560/560 with one expected skip. The App requires no API key or manual model download. It is an ad-hoc-signed research preview tied to the installed Python 3.14 runtime and one English binary task, not a notarized distributable beta. See [Experiment 063](docs/experiment-063-native-macos-technical-preview.md).

## Experiment 064 — Self-Contained macOS Runtime (frozen)

Experiment 064 removes the preview's installed-Python runtime dependency. `VDNC Preview.app` now carries its Python 3.14 interpreter, standard library, required packages, VDNC service, signed tiny model/tokenizer, and the OpenSSL/zstd libraries used by the executed path. Mach-O dependencies are rebound to App-local paths and modified extensions are re-signed. The target-Mac probe passes 10/10: a real VERIFIED neural run reports an App-local interpreter prefix and module paths, 34 App-local dynamic images, zero dynamic images from `/Library/Frameworks/Python.framework`, a valid deep signature, a 6/6 native App sub-probe, and zero external AI API calls. Targeted tests pass 9/9 and full regression passes 565/565 with one expected skip. The 79 MiB App still needs Developer ID signing, notarization, clean-second-Mac installation proof, license inventory and broader capabilities before distribution. See [Experiment 064](docs/experiment-064-self-contained-python-runtime.md).
