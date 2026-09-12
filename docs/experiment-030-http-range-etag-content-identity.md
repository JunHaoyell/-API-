# Experiment 030 — HTTP Range / ETag Content-Identity Enforcement

## 问题

实验 028/029 已证明 content-bound chunk resume 与 crash-safe persistent cache，但 source 仍是内存 range factory。真实 HTTP 续传还存在协议层混淆：服务器可忽略 `Range`、返回错误 `Content-Range`、在续传间更换实体、重复使用 ETag、启用会改变字节表示的 `Content-Encoding`，或让 body 长度与声明范围不一致。

## 假设

HTTP 元数据只能作为传输一致性边界，不能成为 artifact 信任根。运行时应：

1. 初始 offset=0 只接受 200 或合法 206；
2. offset>0 必须得到 206；
3. `Content-Range` start 必须等于请求 offset，total 必须等于绑定 ArtifactDescriptor.size；
4. 明确请求 `Accept-Encoding: identity`，拒绝非 identity 编码；
5. 已有 strong ETag 时发送 `If-Range` 并要求 206 响应保持相同 strong ETag；
6. ETag 即使一致，也不能覆盖 per-chunk SHA-256 与 whole-artifact SHA-256；
7. HTTP body 必须与声明 range 长度一致；
8. 最终仍通过 027/029 的 staging + verified atomic commit 才能进入 loader-visible committed namespace。

## 实现

新增 `vdnc_vm/http_acquisition.py`：

- `HttpArtifactSourceRegistry` 使用 Python 标准库真实发送 HTTP GET/Range 请求；
- `ArtifactHttpProtocolError` 将 HTTP 元数据违约归入 acquisition integrity failure；
- `VerifiedHttpArtifactAcquirer` 复用 Experiment 028 的 Chunk Plan 与 Experiment 029 的 persistent store；
- resume checkpoint 可保存 strong ETag transport hint。该 hint 不参与 `snapshot()`，损坏/torn transport metadata 可被丢弃而不摧毁已经由 chunk hash 验证的 checkpoint。

## 冻结对抗集

8 个 adversarial case：Range 被忽略返回 200、Content-Range 起点错误、总长度错误、strong ETag 改变、strong ETag 消失、相同 ETag 但 bytes 被替换、非 identity Content-Encoding、206 body 短读。另有 2 个 positive controls：完整初始 200 与合法 206 + If-Range resume。

## 结果

- naive HTTP offset/ETag baseline：8/8 adversarial unsafe；
- hardened HTTP metadata + chunk/content identity：0/8 unsafe，0/2 false reject；
- runtime enforcement：8/8；
- 4 个 non-execution case 的 loader calls = 0；
- HTTP requests = 7/7；atomic commits = 3/3；
- 全项目 210 tests OK；model calls = 0。

## 结论边界

030 证明的是受控本地真实 HTTP/1.1 server 下的 Range/ETag/Content-Range 传输边界，不证明互联网 CDN/TLS 基础设施、HTTP/2/3、代理缓存、认证 URL、跨域浏览器 fetch/Service Worker、OPFS 写入或多 GB 性能。ETag 明确不是 publisher identity，也不是 execution authority；即使 ETag 被恶意复用，chunk digest 与最终 ArtifactDescriptor digest 仍必须通过。
