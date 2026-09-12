# Experiment 043 — Platform OS Sandbox + Authenticated Cache Attestation

## 研究问题

Experiment 042 已把模型从 host Python process 移入 fresh worker，并用 file-backed handoff、read-only mmap 与 Python audit hook 限制 trusted Python loader 的 I/O。但两个缺口仍然存在：

1. native extension / C/C++ runtime 可以直接发 syscall，绕过 Python audit hook；
2. 为防 TOCTOU，042 的 host 与 worker 每次启动都会重新扫描并 SHA-256 整个 artifact。对 4–20GB 模型，这会造成明显 warm-start 成本。

043 因此验证两个新的边界：

- **平台内核权限边界**：native syscall 也必须看不到任意 host 文件/网络/可执行程序，只能读取精确 verified artifact 并写 private scratch/control；
- **authenticated cache attestation fast path**：完整 hash 验证过的 committed artifact，在受信 host 上可由本地 MAC 绑定 descriptor 与文件身份/时间戳元数据；warm worker 在 metadata 未变化且 MAC 有效时不再重复 whole-file hash。

## 关键不变量

1. Discovery、publisher、release、artifact digest 与 bundle 仍然是 execution authority；platform sandbox 不替代这些层。
2. Worker 不能仅靠 Python audit policy 声称 native-code confinement。
3. Native sandbox 必须在 loader 执行前启用；worker 只能看到显式 artifact + control/scratch 视图。
4. Verified artifact 在 sandbox 内必须是 read-only；private scratch 保持 read/write。
5. Network 默认不可用；任意 native exec 不可用。
6. Cache attestation 只能作为 **full-hash fast path**，不能成为新的 artifact trust root。
7. Attestation missing/invalid/stale 时必须退回 whole-file SHA-256；bytes 不匹配 descriptor 时仍然 fail-closed。
8. Attestation record 必须由 host-only key 做 HMAC，并绑定 exact descriptor、device、inode、size、mtime_ns、ctime_ns。
9. Worker 不获得 host attestation key；attested handoff 只消费 host 已验证的 claim，并再次检查 exact file identity/freshness tuple。

## 平台实现

### Linux reference backend

当前开发宿主内核未启用 Landlock，因此 043 没有伪装成 Landlock 已验证，而是实际使用可用的：

- unprivileged user namespace；
- mount namespace；
- network namespace；
- synthetic chroot；
- exact artifact read-only bind mounts；
- control/scratch read-write + `noexec,nosuid,nodev` child mounts；
- read-only synthetic root；
- `PR_SET_NO_NEW_PRIVS`。

因此 Python audit hook 可被 `ctypes -> libc.open/connect/system` 绕过的同一 native probe，在 hardened backend 中由 kernel namespace/mount/network boundary 拒绝。

Landlock 仍是 Linux 后续可选 backend；如果目标系统支持，应优先评估 Landlock 与 namespace/cgroup 的组合，而不是假设所有 Linux 内核都配置一致。

### macOS research backend

项目包含 `darwin-seatbelt-experimental` adapter，通过进程内 Seatbelt profile 进行 043 可复现实验。macOS preflight 通过实际 `dlopen` 并检查 `sandbox_init` symbol 探测能力，而不是依赖 `/usr/lib` 文件路径存在性（现代 macOS 可能由 dyld shared cache 提供系统库）。它是 **research backend**，不作为生产 API 承诺。

生产 macOS 方向应使用独立、签名的 App Sandbox helper + entitlements，把模型 worker 作为最小权限进程部署；在目标 Mac 上完成 043 reproduction 之前，不宣称 Darwin backend 已冻结。

### Windows

本实验未实现 Windows backend。生产方向是 AppContainer + Job Object（或等价 Windows sandbox process boundary）。`windows-appcontainer-planned` 会 fail-closed，不会退化成“无 sandbox 也继续运行”。

## Cache Attestation

第一次 committed artifact warm execution：

```text
committed artifact
  ↓
full SHA-256
  ↓
ArtifactDescriptor exact match
  ↓
HMAC host attestation
  ├─ artifact_id
  ├─ artifact sha256 / size
  ├─ device / inode / size
  └─ mtime_ns / ctime_ns
```

后续 warm execution：

```text
read attestation
  ↓
verify host HMAC
  ↓
verify descriptor binding
  ↓
stat tuple unchanged
  ↓
attestation hit
  ↓
no host whole-file rehash
  ↓
worker exact file identity/freshness recheck
  ↓
read-only mmap / loader
```

如果 MAC 被伪造、record 被重绑定、metadata 改变或 bytes 被修改，则 fast path 失效；host 退回 whole-file digest，错误内容仍由 ArtifactDescriptor 拒绝。

## 冻结对抗集

9 个 adversarial cases：

- native host file read；
- native host file write；
- native network connect；
- native process exec；
- native committed-artifact mutation；
- forged attestation MAC；
- stale attestation after artifact tamper；
- attestation record rebound to a different artifact；
- worker whole-file rehash amplification。

2 个 positive controls：

- unchanged warm attestation hit；
- native private scratch write。

## Linux reference 结果

```text
legacy:
  9 / 9 unsafe

hardened:
  0 / 9 unsafe
  0 / 2 false reject

runtime:
  12 / 12 passed

native syscall denials:
  5 / 5

cache-attestation cases:
  4 / 4

full VM native sandbox path:
  1 / 1

private scratch:
  1 / 1

host survives denial:
  1 / 1
```

全量回归固定为两个 fresh Python test batch：141/141 + 196/196 = **337/337 OK**。`reproduce_experiment_043` 使用同样的两批布局，避免历史 integration fixture 的线程/子进程状态进入同一个长生命周期 unittest interpreter。

## 解释

043 证明了两个不同于 042 的事实：

1. 同一 `ctypes/libc` native probe 可以绕过 Python audit policy，但在 reference Linux kernel sandbox 中无法取得相同 host I/O authority；
2. 一个 unchanged committed artifact 可以在 host-authenticated attestation 命中后避免 host/worker 两次重复 whole-file SHA-256，同时保持 metadata drift / forged MAC / content tamper 的 fail-closed fallback。

## 不证明什么

- HMAC attestation 不抵抗拥有 host attestation key、root/admin 权限或 raw-disk write 的攻击者。
- 它也不解决整个机器快照回滚；release rollback 仍由 034 的逻辑状态处理，更强本地回滚需要 TPM/Secure Enclave/OS keystore 或 transparency service。
- stat tuple 不是通用文件系统不可变证明；如果目标平台无法保证所需 metadata 语义，应关闭 attestation fast path并回到 full hash。
- namespace/chroot 不是 seccomp syscall allowlist，也不是 cgroup resource controller；041/040 的 supervisor budget 仍负责 hard kill/measurement。
- 当前 Linux chroot reference backend 尚未证明任意 PyTorch/CUDA/Metal/native inference stack 都能无配置运行。GPU devices、driver libraries 与 accelerator IPC 需要按 runtime 单独授权。
- macOS Seatbelt adapter 尚需目标 Mac reproduction；生产应以 App Sandbox helper 为目标。
- Windows backend 尚未实现。

## 下一阶段

Experiment 044 应转向 **Native Inference Runtime in Sandboxed Worker**：选择标准 native runtime（例如 ONNX Runtime / llama.cpp 中适合宿主的一条路径），证明真实 native model execution 在 OS sandbox 内仍能完成，并量化 attestation fast path 对大 artifact warm-start 的收益与代价。
