# Experiment 046 — Independent Engine-Family Capability Execution

## Question

Experiment 045 removed application dependence on TorchScript versus `torch.export`, but both execution paths still belong to the PyTorch/ATen/LibTorch runtime family. Experiment 046 asks a stricter question:

> Can the same abstract neural capability be executed by two genuinely independent native engine families without changing application code, while preserving all publisher, release, artifact, resource, runtime-budget, cache-attestation, and OS-sandbox boundaries?

The reference pair is deliberately small and auditable:

1. **PyTorch/ATen engine** — the Experiment-045 `torch.export` program.
2. **Standalone C/libm engine** — a loader-owned C runtime that parses a runtime-neutral 200-byte float32 weight artifact and performs the 4→6→2 MLP with `tanhf`.

The C forward path does not call PyTorch, ATen, LibTorch, TorchScript, or `torch.export`.

## Artifact separation

Both engines implement the same frozen neural semantics and weights, but the artifacts are unrelated formats:

- PyTorch implementation: `application/x-pytorch-exported-program` PT2 archive.
- C implementation: `application/vnd.vdnc.mlp-f32-v1`.

The C artifact format is:

- magic: `VDNCMLP1`
- version: `1`
- dimensions: input=4, hidden=6, output=2
- 44 little-endian float32 parameters: `fc1.weight`, `fc1.bias`, `fc2.weight`, `fc2.bias`

Total size is exactly **200 bytes**. Export tooling uses the frozen reference model to obtain the same weights, but C inference is independent at execution time.

## Trusted runtime preload versus model parsing

The standalone C runtime is trusted loader code. A fresh worker compiles/maps that loader-owned C source before the OS sandbox closes the runtime filesystem. This preload does **not** open or parse the model artifact.

After Experiment-043 kernel sandbox activation, the C engine itself calls `fopen()` on the exact read-only verified artifact path and computes the forward pass. Therefore the model remains inside the existing artifact identity and OS filesystem boundary.

This compiler-backed engine is a research reference backend, not a production deployment recommendation. A product would normally ship a signed native runtime rather than requiring a compiler on the client.

## Cross-engine semantic comparison

Independent math libraries are not required to produce bit-identical transcendental results. Experiment 046 therefore records both raw float32 outputs and a backend-neutral canonical capability digest.

For every probe:

1. each engine returns its raw two-float output as worker telemetry;
2. the experiment requires maximum absolute difference ≤ `1e-6`;
3. each engine independently quantizes the two outputs to 1e-6 units and hashes the resulting two signed integers;
4. the capability result digest must match.

The canonicalization does not replace the raw numeric comparison; both conditions are mandatory.

On the Linux reference host, for `[101, 7592, 2088, 102]`:

- PyTorch/ATen: `[0.06530820578336716, -0.031824901700019836]`
- standalone C/libm: `[0.06530820578336716, -0.03182489797472954]`
- maximum absolute difference: about `3.73e-9`
- canonical capability digest: identical

Both workers reported `native_inference_calls=1`, `artifact_rehash_bytes=0`, and the Experiment-043 kernel sandbox backend.

## Frozen boundary corpus

The backend/engine-specific legacy boundary is tested against eight portability/fallback scenarios plus two positive controls:

- application names an engine;
- preferred PyTorch loader unavailable;
- preferred PyTorch artifact missing;
- preferred PyTorch acquisition returns wrong bytes;
- a cached independent engine is ignored;
- preferred engine removed;
- engine-specific task is unnecessarily required;
- failed preferred engine is not automatically replaced;
- direct PyTorch valid control;
- direct standalone-C valid control.

Results:

- engine-specific legacy: **8/8 portability failures**;
- engine-independent capability resolver: **0/8 failures**;
- positive-control false rejects: **0/2**.

## Runtime enforcement corpus

Ten runtime cases are frozen:

1. real PyTorch/ATen native inference;
2. real standalone-C/libm native inference;
3. two-probe cross-engine numeric/canonical equivalence;
4. both cached: smaller compatible C artifact is selected;
5. PyTorch loader unavailable → C;
6. PyTorch artifact missing → C;
7. PyTorch acquisition integrity failure → C via real fallback route;
8. cached PyTorch beats acquirable C because verified cache state remains first-order policy;
9. untrusted C publisher is filtered before execution;
10. neither engine available → pre-worker rejection.

Frozen result:

- runtime: **10/10**;
- independent native engine controls: **2/2**;
- equivalence probes: **2/2**;
- automatic engine selection/fallback: **4/4**;
- untrusted independent-engine filtering: **1/1**;
- no-engine pre-worker rejection: **1/1**;
- external AI API calls: **0**.

## Regression

Experiment-046 adds 10 tests. The verified regression layout is:

- historical batch A: **141/141**;
- historical batch B: **196/196**;
- Experiment 044 targeted native sandbox tests: **10/10**;
- Experiment 045 targeted backend-format tests: **10/10**;
- Experiment 046 independent-engine tests: **10/10**.

Total: **367/367**.

## What this proves

Experiment 046 is the first reference proof in this project where the same abstract capability can resolve between execution engines that do not share the PyTorch/ATen inference implementation.

It therefore strengthens the architectural claim from:

> developers target capabilities, not models or model formats

into:

> developers can target a capability without binding the application to one inference-engine family.

## What this does not prove

The standalone C engine is intentionally tiny and purpose-built. It proves engine-family independence of the VNC-VM execution architecture, but it is not evidence that arbitrary production ONNX/GGUF/ExecuTorch models already work.

Important remaining work:

- ONNX Runtime as a widely deployed independent third-party engine;
- llama.cpp/GGUF or ExecuTorch as an additional independent engine family;
- production packaging of signed native runtimes instead of runtime compilation;
- larger operator sets, dynamic shapes, quantization, accelerator providers, and GPU/VRAM accounting;
- cross-engine verifier policy for task-level semantic equivalence beyond this tiny deterministic MLP.

As of 2026-09-12, ONNX Runtime publishes CPython 3.14 macOS ARM64 wheels, so the target Mac is suitable for the next third-party-engine experiment. The current development container cannot reach PyPI, so Experiment 046 does not claim an ONNX Runtime execution result.
