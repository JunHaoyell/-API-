# Experiment 049 — Native Capability Discovery, Attestation, Negotiation, and Binding

## Research question

Can VDNC-VM accept an application request for an **abstract neural capability** and bind it to a platform-provided implementation without the application naming a model, runtime, browser, OS vendor, or cloud API?

Experiment 049 is deliberately above Experiment 047/048. It does not ask how to execute ONNX or how to persist a model. It asks whether heterogeneous native AI surfaces can become evidence sources for one verification-first capability boundary.

## Why this is now testable

Current platforms expose pieces of the required substrate, but in incompatible shapes:

- Apple Foundation Models exposes `SystemLanguageModel` availability and capability inspection; on current APIs, `LanguageModelCapabilities` can describe guided generation, tool calling, reasoning, and vision.
- Chrome exposes `LanguageModel.availability()` with `unavailable`, `downloadable`, `downloading`, and `available` states. The browser manages initial model provisioning, and subsequent use is local.
- WebNN exposes `navigator.ml` as a hardware-agnostic low-level neural graph API. It does **not** itself mean a text-generation model exists.
- Windows AI APIs similarly expose ready-state / platform-managed local capabilities, but they are not exercised by the Mac target harness in this experiment.

These APIs are useful evidence sources, not a cross-platform capability VM. VDNC-VM must normalize and verify them.

## New VM objects

`vdnc_vm/native_capability.py` introduces:

1. `NativeCapabilityContract` — application-visible request with no provider/model identity.
2. `NativeCapabilityObservation` — normalized output of a trusted platform adapter.
3. `NativeChallengeEvidence` — an execution challenge bound to the same provider and probe nonce.
4. `NativeCapabilityAttestation` — content-bound observation + challenge evidence.
5. `NativeCapabilityVerifier` — enforces adapter trust, nonce freshness, capability semantics, locality, modalities, language/context/features, challenge success, and remote-inference policy.
6. `NativeCapabilityResolver` — ranks only verified candidates and returns an opaque binding handle.

The word **attestation** here means a content-bound VM evidence record. It is not TPM, Secure Enclave, remote attestation, code signing, or packet capture.

## Security boundary

A provider gains no execution authority merely because:

- an API exists;
- a provider says it supports a feature;
- the OS/browser says a model is downloadable;
- an untrusted adapter returns plausible JSON;
- a stale observation is replayed;
- a low-level runtime such as WebNN is present; or
- a remote provider has richer capabilities.

The hardened resolver requires a trusted adapter, a fresh probe nonce, a matching capability contract, verified local execution semantics, and a successful challenge before binding.

## Deterministic boundary corpus

The 8 adversarial + 2 positive-control corpus covers provider lock-in, static self-declarations, untrusted adapters, stale probe replay, remote/locality confusion, WebNN-to-text misclassification, challenge failure, and treating `downloadable` as `available`.

Expected candidate result:

- legacy provider-specific/self-declared integration: 8/8 adversarial failures;
- verification-driven native attestation: 0/8 failures;
- positive-control false rejects: 0/2.

## Enforcement corpus

The 12-case enforcement suite verifies:

- application contract contains no provider/model identity;
- verified on-device candidate wins over a browser-managed local candidate when both satisfy the same contract;
- unavailable primary falls back to another verified provider;
- untrusted adapter, failed challenge, stale nonce, remote locality, wrong capability class, missing features, and insufficient context are filtered before binding;
- attestation digest changes when observed capabilities change; and
- no eligible candidate means zero execution attempts.

## Real target probes

### Chrome

`browser/experiment049/` probes `LanguageModel.availability()` and `navigator.ml`. If Chrome's language model is already `available`, it creates a session, then the runner forces the browser context offline and executes a structured-output challenge. If availability is `downloadable`/`downloading`, provisioning is not triggered unless the reproduction command includes `--allow-platform-download`; the real button click provides the user activation required by Chrome.

This proves more than static API presence, but Playwright offline emulation is not packet capture of browser/OS background services.

### Apple

`native/experiment049/apple_foundation_probe.swift` probes `SystemLanguageModel.default`, availability, context size, supported languages, current capability flags when available, and performs a live text-generation challenge. The API is platform-defined as on-device; the harness does not disable the Mac's host networking, so this is not an independent network-isolation proof.

## Reproduction

```bash
python3 -m pip install -r requirements-049.txt
python3 -m experiments.reproduce_experiment_049
```

If Chrome reports `downloadable` or `downloading` and you want to test platform-managed provisioning:

```bash
python3 -m experiments.reproduce_experiment_049 --allow-platform-download
```

Targeted regression:

```bash
python3 -m experiments.reproduce_experiment_049 --full-regression
```

## Freeze gate

049 should freeze only after:

1. deterministic boundary = 8/8 legacy failures → 0/8 hardened, 0/2 false rejects;
2. enforcement = 12/12;
3. at least one real platform language capability executes a live challenge through its native API; and
4. the evidence clearly distinguishes `available` from merely `downloadable`, and a low-level graph runtime from a ready-to-use language capability.

A stronger multi-provider result is desirable when both Apple `SystemLanguageModel` and Chrome `LanguageModel` are available on the same Mac, but lack of a second provider is recorded as platform availability evidence rather than converted into a fake pass.

## What 049 does not prove

- It does not prove hardware-backed identity of the platform runtime.
- It does not prove that provider capability declarations are semantically complete.
- It does not provide packet-level proof of zero background network traffic.
- It does not yet connect the native binding handle into the full `NeuralCapabilityVM` step executor.
- It does not normalize Windows AI APIs on a real Windows host.
- It does not solve provider updates changing model behavior after an OS/browser upgrade.

The next experiment should integrate a verified native binding as a first-class concrete implementation inside `NeuralCapabilityVM`, including outcome routing and verifier reuse, without leaking provider identity into task bytecode.
