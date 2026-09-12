# Experiment 050 — Cross-Platform Capability Portability / Provider Churn

Status: **CANDIDATE**

## Research question

Can the Verification-Driven Neural Capability VM keep the *application contract* stable across operating systems and backend/provider replacement, while moving platform-specific discovery, attestation, semantic conformance, and execution binding behind the VM boundary?

The experiment is intentionally stricter than a provider wrapper. Application code must not branch on macOS/Windows/Linux, must not name Apple/Chrome/Phi/Aion/Foundry/ONNX/PyTorch, and must not receive provider identity in its public lease.

## Core hypothesis

A portable neural application should request a capability such as:

```text
neural.text.generate
local_only
min_context_tokens >= 2048
guided_generation
semantic_profile = vdnc.text.generate.structured.v1
```

The host VM may satisfy that request using different verified backends:

```text
macOS   -> Apple Foundation Models / Chromium LanguageModel / VM-local runtime
Windows -> Windows AI built-in language capability / Chromium LanguageModel / VM-local runtime
Linux   -> Chromium LanguageModel / VM-local runtime
```

The public application object is `PortableCapabilityLease`. It contains a capability ID, contract digest, semantic profile, semantic-evidence digest and opaque handle. It intentionally omits platform, provider, model, adapter and API-surface identity.

## Why provider churn is a first-class experiment

As of 2026-09-12, Microsoft documents that Phi Silica is being replaced by Aion Instruct: Insider rollout is planned for October 2026 and retail rollout/removal of Phi Silica for November 2026. This is a concrete example of why application code must not use model identity as the capability contract.

Experiment 050 therefore treats `windows.ai.phi-silica` and `windows.ai.aion-instruct` as two internal provider generations that can satisfy the same portable request *only after independent verification*. The experiment does not assume they are behaviorally identical; semantic conformance evidence is required for each generation.

## Evidence layers

### 1. Portable request

`PortableCapabilityRequest` wraps the Experiment 049 `NativeCapabilityContract` and adds a semantic-profile identifier. The request has no host, OS, provider or model field.

### 2. Native attestation

Experiment 049 remains the lower-level verification layer: trusted adapter, fresh nonce, live observation, locality, capability/features/context constraints, offline challenge where required, and no observed remote inference.

### 3. Portable semantic evidence

Experiment 050 adds `PortableSemanticEvidence`. It is content-bound to the native attestation digest and requires:

- matching semantic profile,
- same provider binding as the attested native capability,
- fresh nonce,
- executed + passing semantic challenge,
- zero observed remote inference requests,
- provider-free public surface,
- all declared semantic invariants to pass.

### 4. Host scoping

A candidate from another OS cannot be bound on the current host. Cross-platform portability means the *same request* is independently verified on each host, not that a macOS attestation can be replayed on Linux or Windows.

### 5. Provider-blind public lease

The VM keeps provider identity in the internal audit/execution binding, but the application receives only `PortableCapabilityLease`.

## Deterministic results in the development container

- legacy OS/provider-specific boundary: 8/8 adversarial portability failures
- portable VDNC boundary: 0/8 failures; 0/2 positive-control false rejects
- portability enforcement: 18/18
- provider-blind public lease: 1/1
- Windows Phi -> Aion replacement preserves portable contract semantics: 1/1
- public lease schema stability across Apple / Phi / Aion / Chrome / Foundry fixture backends: 1/1
- no conformant backend -> pre-execution rejection: 1/1
- Experiment 047–050 R2 targeted regression: 54 tests OK, 2 skipped because the development container lacks the corresponding real ORT host conditions

These are deterministic/fixture results. They are not empirical proof that Windows or Linux native/backend APIs executed in this container.


## R1 live-probe correction

The first Experiment 050 live Chrome probe used Playwright to launch the browser. That launch mode is not neutral for this experiment because Playwright normally supplies test switches that disable component updates/background networking, while Chrome built-in AI depends on browser-managed model/component provisioning. R1 therefore launches Google Chrome natively with a dedicated persistent profile and attaches over CDP. It also retains failed/unavailable Apple and Chrome candidates in the host record with explicit rejection/probe-failure reasons instead of silently dropping them. The portable contract, contract digest, deterministic corpus, and 18-case enforcement suite are unchanged.

The original macOS `chromium-language-model: unavailable` record must therefore be treated as an *instrument-confounded observation*, not as proof that the host lacks a local language capability.

## R2 provisioning + Apple SDK-ladder correction

The target Mac R1 record observed Chrome `LanguageModel.availability()` as `downloadable`. R2 represents this as `provisionable_pending_user_activation`: the capability is discoverable and Chrome says it can be provisioned, but it is not contract-conformant until explicit user activation allows browser-managed provisioning and the offline structured challenge passes.

R2 also splits the Apple probe into a baseline availability compile/run stage and a separate `@Generable` structured-output semantic stage. Newer SDK-only inspection symbols are no longer referenced by the baseline probe. This prevents a toolchain/API-surface mismatch from erasing the more basic fact that `FoundationModels.SystemLanguageModel` may be present. Only the structured stage can satisfy `vdnc.text.generate.structured.v1`.

## Live host-record protocol

Run:

```bash
python3 -m experiments.reproduce_experiment_050
```

The runner creates `reproduction-050/host-record.json`. On every desktop OS it probes the Google Chrome `LanguageModel`/WebNN path when available. On macOS it additionally reuses the Experiment 049 Apple `SystemLanguageModel` live probe.

If Chrome reports a platform model as `downloadable` or `downloading`, it is *not* treated as ready. A user can explicitly opt into platform-managed provisioning with:

```bash
python3 -m experiments.reproduce_experiment_050 --allow-platform-download
```

To compare a host record from another OS:

```bash
python3 -m experiments.reproduce_experiment_050 \
  --compare-record /path/to/windows-or-linux-host-record.json
```

or directly:

```bash
python3 -m experiments.cross_platform_live_compare \
  reproduction-050/host-record.json \
  /path/to/other-host-record.json
```

## Freeze criterion

Experiment 050 remains **CANDIDATE** until all of the following are true:

1. at least two *distinct OS families* produce live host records;
2. every compared record has the same `contract_digest`;
3. every record has the same `semantic_profile_id`;
4. every host record has at least one live backend that passes the semantic challenge;
5. no compared record relies on a remote AI inference API for the claimed capability;
6. the provider/model identity remains outside the application-facing lease.

Passing macOS alone does not freeze the experiment. Passing two browsers on the same OS also does not freeze it.

A stronger three-platform milestone is macOS + Windows + Linux live conformance under the same request.

## Current public platform evidence (researched 2026-09-12)

- Chrome Prompt API documentation lists desktop support for Windows 10/11, macOS 13+, Linux, and qualifying Chromebook Plus devices. Mobile Chrome is not supported for foundation-model APIs at this time.
- Microsoft documents Windows AI built-in models and the Phi Silica -> Aion Instruct transition. Phi Silica is local/on-device; Aion Instruct is announced as its replacement.
- Windows ML is a Windows local inference framework based on ONNX Runtime with Windows-managed execution providers. It is a lower-level/custom-model path and should not be confused with a built-in text capability.
- Microsoft Foundry Local supports Windows, macOS Apple silicon, and Linux, runs inference locally, and can manage model acquisition/runtime selection. Network access may still be used for first-time model/component downloads.
- W3C WebNN is a low-level neural-network inference hardware-acceleration API; its existence alone is not evidence for `neural.text.generate`.

Sources:
- https://developer.chrome.com/docs/ai/prompt-api
- https://learn.microsoft.com/en-us/windows/ai/apis/phi-silica
- https://learn.microsoft.com/en-us/windows/ai/new-windows-ml/overview
- https://learn.microsoft.com/en-us/azure/foundry-local/what-is-foundry-local
- https://www.w3.org/TR/webnn/

## Claim boundary

Experiment 050 demonstrates a VM design in which the *portable contract and public application lease* are decoupled from platform/provider identity. Until the live-host freeze criterion is met, it does **not** claim empirical cross-platform portability. It also does not claim TPM/Secure Enclave remote attestation, packet-level network proof, or semantic equivalence beyond the defined challenge profile.
