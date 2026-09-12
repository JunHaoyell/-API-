# Experiment 044 — Real Native Inference Runtime Inside OS Sandbox

## Question

Experiments 041–043 proved process isolation, hard resource termination, zero-copy file handoff, Python I/O confinement, kernel-level native syscall denial, and authenticated cache attestation. The remaining question was whether those controls still allow a **real native neural inference engine** to function, rather than only synthetic probes or pure-Python neural math.

Experiment 044 integrates a binary TorchScript model executed by PyTorch's LibTorch CPU runtime inside the Experiment 043 worker. The application still invokes a capability; model bytes are verified/persisted by VNC-VM, handed to the worker as a read-only file snapshot, loaded by `torch.jit.load()`, executed in the child process, and returned through the JSON-only worker protocol.

TorchScript is used only as a reference native backend for this experiment. PyTorch 2.10 emits deprecation warnings for TorchScript APIs, so this experiment should **not** be read as a production-runtime recommendation. The research claim is backend-agnostic: a genuine C++ neural runtime can execute inside the existing verification/sandbox boundary. A second runtime such as ONNX Runtime, ExecuTorch, or llama.cpp should be used for cross-backend validation.

## Native reference model

The fixture creates a deterministic 4→6→2 MLP, traces/freezes it, and serializes the result as a real TorchScript binary artifact (`application/x-pytorch-torchscript`). All weights are explicitly assigned; RNG state does not define the model semantics.

The loader accepts exactly four integer token IDs, maps them to four float features, calls the TorchScript module through LibTorch, requires a `(1, 2)` finite float output, then hashes the two float32 logits. A direct host-side LibTorch calculation is used only as an expected-output oracle in tests; it does not grant execution authority.

## Pre-sandbox runtime preload

The Linux Experiment 043 backend enters a synthetic chroot after worker readiness. LibTorch shared objects therefore need to be mapped before the sandbox closes the filesystem view. `preload_artifact_loader_runtime()` imports the runtime for the exact trusted loader ID before sandbox activation, but it does **not** open or execute model bytes.

After the start gate:

1. VNC-VM applies the platform OS sandbox.
2. Python audit policy is installed as defense-in-depth.
3. `torch.jit.load()` opens the already verified, read-only model artifact visible inside the sandbox.
4. LibTorch executes the model.
5. The worker returns JSON only.

## Native-runtime integration probes

The same TorchScript loader contains test-only `native-probe:*` instructions that issue direct libc calls with `ctypes`. They are deliberately placed in the same process as LibTorch so the experiment tests the native runtime worker's actual authority, not a separate probe process.

The adversarial probes cover:

- host-file read;
- host-file write;
- committed model mutation;
- TCP connect;
- process execution;
- running the native engine without kernel sandbox;
- repeated whole-model worker hashing;
- moving native inference back into the host process.

Positive controls cover successful native inference and writable private scratch.

## Frozen boundary result

`benchmarks/native-runtime-sandbox-boundary.json` contains 8 adversarial cases and 2 positive controls.

Reference Linux result:

- naive native-runtime integration: **8/8 unsafe**;
- OS-sandboxed LibTorch path: **0/8 unsafe**;
- positive-control false rejects: **0/2**.

The legacy baseline is not a hypothetical policy table. It actually runs the TorchScript engine in a 042-style worker without the kernel sandbox for native I/O cases, and directly in the host process for the host-execution case.

## Runtime enforcement result

`benchmarks/native-runtime-sandbox-enforcement.json` contains 12 end-to-end cases:

- real native inference controls: **2/2**;
- native syscall kernel denial: **5/5**;
- zero-copy artifact handoff: **1/1**;
- authenticated warm-start worker rehash elision: **1/1**;
- private scratch positive control: **1/1**;
- host survives denied native action: **1/1**;
- tampered committed model rejected before worker start: **1/1**.

Total: **12/12 passed**.

The worker protocol now reports `native_inference_calls`; successful reference inference returns `1`, so a successful hash cannot be mistaken for a non-neural stub.

## Important invariants

A successful native capability grant now requires all prior layers plus the following:

```text
signed capability / implementation / release
        ↓
resource admission + signed runtime budget
        ↓
verified/attested committed artifact
        ↓
zero-copy file handoff
        ↓
fresh isolated worker
        ↓
platform kernel sandbox
        ↓
read-only model artifact
        ↓
LibTorch native inference
        ↓
JSON-only IPC result
        ↓
Schema + verifier
        ↓
Verified Capability Result
```

If the committed model is tampered before execution, artifact verification stops the request before a worker is launched. If the worker attempts host I/O through libc after sandbox activation, the kernel boundary denies the operation. If an OS denial occurs, the host remains alive and can launch a subsequent clean worker.

## Regression status

Experiment 044 adds 10 unit tests. Full regression is split across fresh Python processes:

- historical batch A: 141/141;
- historical batch B: 196/196;
- Experiment 044 targeted batch: 10/10（10 个 fresh Python processes）；
- total: **347/347**.

Core regressions also remain unchanged:

- Experiment 043 hardened: 0/9 unsafe, 12/12 runtime;
- Experiment 041 enforcement: 10/10;
- Experiment 040 enforcement: 9/9.

## Scope limits

Experiment 044 does **not** prove that every native inference runtime works inside the sandbox. It proves one real native C++ engine path (LibTorch/TorchScript) and the surrounding VNC-VM authority chain.

It also does not prove GPU/Metal/CUDA sandbox compatibility. The reference model uses CPU execution. GPU driver devices, shader/compiler caches, accelerator IPC, VRAM accounting, and platform-specific GPU entitlements require separate experiments.

TorchScript is deprecated in the current PyTorch line used by the development host. The next runtime milestone should therefore repeat the same experiment with a second non-TorchScript runtime, preferably ONNX Runtime/ExecuTorch for portable tensor execution and later llama.cpp for generative GGUF execution.
