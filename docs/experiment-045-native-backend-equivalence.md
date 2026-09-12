# Experiment 045 — Native Backend/Format Equivalence and Automatic Fallback

## Research question

Can one abstract VDNC capability remain independent of a concrete native model format/backend path while preserving the publisher/release/artifact/resource/budget/sandbox chain established in Experiments 033–044?

Experiment 045 uses two independently serialized implementations of the same frozen 4→6→2 neural network:

- `TorchScript` artifact loaded through `torch.jit.load()` / LibTorch;
- `torch.export` `ExportedProgram` artifact loaded through `torch.export.load()` and executed through ATen.

These are **two distinct serialization/loading paths inside the PyTorch native runtime family**. They are not claimed to be two independent engine families such as ONNX Runtime vs llama.cpp. Engine-family cross-validation remains a later experiment.

The application requests only:

```text
neural.transformer.probe
```

It does not name TorchScript, `torch.export`, a loader id, or a model file.

## New implementation path

Experiment 045 adds `vdnc.torch-export-native-probe/v1`. The loader consumes only the exact verified `application/x-pytorch-exported-program` artifact and returns the same canonical float32 output fingerprint used by the TorchScript reference path.

`torch.export.load()` lazily imports PT2 serialization modules. The Experiment-043 Linux chroot intentionally hides the general Python installation after sandbox closure, so a naive `torch.export` integration failed inside the sandbox. The fix does **not** widen the sandbox. Instead, before sandbox closure the trusted loader performs a tiny loader-owned `torch.export` round-trip solely to preload the trusted PT2 runtime code. The application-supplied model artifact remains unparsed until after the kernel sandbox is active.

## Frozen model semantics

Both artifacts are generated from the same deterministic weights and input normalization:

```text
4 float features
→ Linear(4, 6)
→ tanh
→ Linear(6, 2)
→ canonical little-endian float32 output
→ SHA-256 fingerprint
```

The frozen equivalence probe checks multiple token-id inputs and requires exact equality of the canonical float32 fingerprint.

## Boundary corpus

The legacy boundary represents backend-specific application invocation: the application names the TorchScript implementation and therefore cannot transparently use an alternate native path.

The hardened boundary uses the existing Capability Resolver and requires no application-side implementation id.

Eight adversarial portability/resilience cases cover:

1. application-level backend naming;
2. preferred loader unavailable;
3. preferred artifact unavailable;
4. preferred acquisition source corrupt;
5. a verified cached alternate ignored by a backend-specific application;
6. preferred backend removed;
7. application unnecessarily binds a backend-specific task;
8. primary backend execution/acquisition failure without automatic alternate selection.

Two direct-backend positive controls ensure both native implementations remain executable.

Frozen result:

```text
backend-specific legacy boundary:
8 / 8 portability failures

backend-independent capability resolution:
0 / 8 portability failures
0 / 2 false rejects
```

The term *portability failure* is intentional. Not every case is a security vulnerability; several are availability/backend-lock-in failures.

## Runtime enforcement corpus

Ten runtime scenarios cover:

- TorchScript native inference;
- `torch.export` native inference;
- cross-format semantic equivalence;
- stable abstract selection when both are cached;
- TorchScript loader unavailable → `torch.export` selection;
- TorchScript artifact missing → `torch.export` selection;
- corrupt primary source → automatic `torch.export` fallback;
- cached `torch.export` implementation preferred over an acquirable TorchScript candidate;
- untrusted alternate filtered before execution;
- no eligible backend → rejection before any worker starts.

Frozen result:

```text
10 / 10 runtime scenarios passed
native backend controls: 2 / 2
cross-format equivalence probes: 2 / 2
backend fallback/selection cases: 4 / 4
no-backend pre-worker rejection: 1 / 1
external AI API calls: 0
```

Both successful paths continue to use:

- exact Capability/Implementation Manifest binding;
- publisher trust and signed release freshness;
- signed Resource Profile and Runtime Budget Profile;
- persistent artifact identity;
- authenticated cache attestation;
- zero-copy file-backed worker handoff;
- Experiment-043 platform sandbox;
- Experiment-041 worker supervision.

## Regression

The frozen Experiment-045 code passed:

```text
historical batch A: 141 / 141
historical batch B: 196 / 196
Experiment-044 native runtime tests: 10 / 10
Experiment-045 tests: 10 / 10

Total: 357 / 357
```

## What this proves

Experiment 045 demonstrates that an application can target one abstract capability while VDNC selects between two separately packaged native PyTorch model representations without changing application code. It also demonstrates that a runtime-specific lazy-loading requirement can be satisfied without weakening the OS sandbox or parsing remote model bytes before sandbox activation.

## What this does not prove

Experiment 045 does **not** prove independent engine-family portability. TorchScript and `torch.export` both ultimately execute within the PyTorch/ATen/LibTorch ecosystem. It also does not prove GPU backend equivalence, ONNX semantics, GGUF/llama.cpp compatibility, or numerical equivalence across unrelated model implementations.

A stronger next experiment should repeat the same abstract capability with an engine outside the PyTorch runtime family, preferably ONNX Runtime or llama.cpp/ExecuTorch depending on available host support.
