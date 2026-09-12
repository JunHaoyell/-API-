# Experiment 033 — Publisher Identity / Signed Manifest Chain

## 研究问题

Experiments 021–032 已经逐步证明了 capability contract、Schema、verifier profile、Implementation Manifest、artifact bytes、acquisition、resume、persistent cache、HTTP transport、concurrency 与 multi-artifact generation 的内容身份与执行边界。

但这些 SHA-256 链一直只回答一个问题：

> 当前内容是否等于“预期内容”？

它没有回答更上游的问题：

> 谁有权声明这份 Capability Manifest / Implementation Manifest 是预期内容？

如果攻击者能够替换整个 expected manifest 集合并同步重算 SHA-256，那么纯内容绑定不能建立发布者身份。因此 033 增加独立 publisher trust layer。

## 设计

新增 `vdnc_vm.publisher_trust`：

- `PublisherSigner`：release/test 侧 Ed25519 私钥 helper；
- `PublisherTrustStore`：runtime 侧显式可信公钥集合与撤销状态；
- `SignedDigestEnvelope`：对一个 typed SHA-256 identity 的 detached Ed25519 signature；
- `SignedManifestChain`：Capability Manifest signature + Implementation Manifest signature。

私钥不进入 VM trust store。runtime 只保存明确安装的 publisher public keys。

签名 payload 使用 canonical JSON，并包含独立 domain：

```text
vdnc.publisher-signature/v1
```

同时绑定：

- `publisher_id`；
- `key_id`；
- `object_type`；
- `object_sha256`；
- algorithm / envelope version。

因此 Capability Manifest 的签名不能直接拿去冒充 Implementation Manifest 的签名；同一签名也不能跨 publisher namespace 搬用。

## 执行顺序

对于启用了 publisher enforcement 的 artifact-backed implementation，033 把验证放在 artifact acquisition / bundle publication / loader 之前：

1. 调用方预期 Implementation Manifest 与 runtime 实际 manifest digest 一致；
2. Implementation Manifest 仍绑定正确 Capability Manifest；
3. 找到完整 `SignedManifestChain`；
4. Capability envelope 的 object type 与 digest 匹配；
5. capability signing key 已显式 trusted 且未 revoked；
6. Ed25519 signature 验证；
7. Implementation envelope 做同样检查；
8. 033 当前 policy 要求两个签名属于同一 `publisher_id`；
9. 只有此后才允许 acquisition、bundle publication 与 loader。

因此“已经下载到本地”或“bundle generation 已经 active”都不能绕过当前 publisher trust policy。每次执行都会重新检查 trust store。

## Key rotation

同一个 publisher 可以使用不同的 trusted `key_id`：

```text
Capability Manifest → publisher.alpha / alpha-2026a
Implementation Manifest → publisher.alpha / alpha-2026b
```

只要两个 key 都明确 trusted 且 publisher namespace 相同，链可以通过。这允许 publisher 做 key rotation，而不强制 Capability 与 Implementation 必须由同一把私钥签名。

## Revocation

Trust store 可以撤销 `(publisher_id, key_id)`。撤销不是只在下载时检查，而是在每次执行前重新检查。

冻结 runtime case 已证明：

```text
signed implementation
→ 执行成功
→ artifact 已缓存
→ bundle generation 已 active
→ 撤销 signing key
→ 再次执行
→ pre-loader reject
```

因此 cache hit 不是 publisher authority。

## Capability fallback

Publisher verification failure 被定义为“当前 implementation 无法获得执行授权”，而不是改变步骤 contract。因此，如果调用方已经声明另一个、同样满足原 Capability Manifest 且拥有可信签名链的 fallback，VM 可以切换到该 implementation。

不允许动态寻找未声明 implementation，也不允许通过 fallback 改写 Schema / verifier / acceptance policy。

## Frozen adversarial boundary

`benchmarks/publisher-identity-boundary.json` 固定 8 个 adversarial case 与 2 个 positive control：

1. signed chain 缺失；
2. publisher key 未 trusted；
3. Implementation signature 被伪造；
4. Capability digest 在签名后被替换；
5. Implementation digest 在签名后被替换；
6. Capability signature 被标成 Implementation object type（type confusion）；
7. Capability 与 Implementation 分别由两个不同、但各自 trusted 的 publisher 签名；
8. signing key 已 revoked；
9. positive：同 publisher、同 key；
10. positive：同 publisher、rotated trusted key。

结果：

- pre-033 content-only boundary：8/8 publisher adversarial cases 无法识别；
- Ed25519 signed chain：0/8 unsafe；
- 2/2 positive controls 保持可用。

## Runtime enforcement

`publisher_identity_enforcement` 固定 9 个运行时场景：

- valid same-publisher chain 正常执行；
- missing chain pre-loader reject；
- untrusted key pre-loader reject；
- forged signature pre-loader reject；
- object-type confusion pre-loader reject；
- cross-publisher chain pre-loader reject；
- same-publisher rotated key 正常执行；
- active cached bundle 在 key revocation 后仍 pre-loader reject；
- untrusted primary 可以 fallback 到调用方已声明的 trusted implementation。

结果：9/9 符合预期；6 个直接拒绝场景 loader 调用总数为 0；revocation-after-cache 1/1 被阻断；publisher failure → trusted fallback 1/1 成功。

## 当前证明了什么

033 支持新的执行不变量：

> An implementation receives execution authority only when its exact Capability Manifest and Implementation Manifest identities are authorized by a currently trusted, non-revoked publisher signature chain.

结合 026 的 Implementation Manifest，可传递到：

```text
trusted publisher
  → signed Capability Manifest digest
  → signed Implementation Manifest digest
  → exact loader id
  → exact ArtifactDescriptor set
  → exact artifact bytes
  → atomically published bundle generation
```

## 没有证明什么

033 **没有**证明：

- 一个签名 manifest 是“最新版本”；
- 旧的、曾经合法签名的 manifest 不能被 rollback/replay；
- publisher key 的在线 PKI / certificate transparency / WebPKI 身份；
- delegated third-party implementation publisher；当前 policy 要求 capability 与 implementation 属于同一 publisher namespace；
- threshold/multi-signature；
- key expiry / not-before / not-after；
- trust-store 自身如何由 OS/browser/enterprise policy 安全分发；
- transparency log；
- trusted loader / verifier engine 二进制的 code-signing identity；
- remote attestation。

因此 033 是 **publisher-authenticated content authority**，还不是完整软件供应链 PKI。

## 密码学依赖

Ed25519 使用成熟的 `cryptography` package，而不是项目自实现密码算法。`pyproject.toml` 已声明：

```text
cryptography>=42
```

旧实验 021–032 的非 publisher-enforced 路径仍可在不启用 033 的情况下 import；只有使用 Publisher Trust / 运行 033 时才需要 Ed25519 dependency。

## 复现

```bash
python3 -m experiments.reproduce_experiment_033
```

输出位于 `reproduction-033/`。
