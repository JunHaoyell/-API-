# Experiment 047 — ONNX Runtime Third-Party Engine Proof

## Status

**Frozen on target Mac (2026-09-12).**

Experiment 046 proved that VNC-VM's abstract capability layer can cross inference-engine families using PyTorch/ATen and a small loader-owned standalone C reference engine. Experiment 047 raises the bar: the second engine is Microsoft ONNX Runtime, an independently maintained production inference runtime.

The target-Mac reproduction completed with Python 3.14.6, PyTorch 2.12.1, ONNX Runtime 1.30.0 and `CPUExecutionProvider`. The platform sandbox was reported as `darwin-seatbelt-experimental` with `available=True` and `kernel_enforced=True`. The previously pending real-runtime/equivalence gate is therefore satisfied.

## Research question

Can the same abstract `neural.transformer.probe` capability execute through either:

1. `torch.export` / PyTorch-ATen; or
2. ONNX Runtime `CPUExecutionProvider`,

without application code naming either engine, while preserving all previous trust, artifact, sandbox, resource-budget and fallback boundaries?

## ONNX artifact

The reference model is the same frozen 4→6→2 MLP used in Experiments 045–046. Experiment 047 serializes those exact float32 weights into a standard ONNX `ModelProto`:

- IR version: 8
- default-domain opset: 18
- input: `input`, float32 `[1,4]`
- output: `output`, float32 `[1,2]`
- graph: `MatMul → Add → Tanh → MatMul → Add`
- initializers: W1 `[4,6]`, B1 `[6]`, W2 `[6,2]`, B2 `[2]`

The project uses `vdnc_vm.onnx_minimal` only to construct and statically inspect this tiny standard ONNX protobuf. It does **not** implement ONNX inference. Real execution is delegated to the separately installed `onnxruntime` package.

The generated artifact is currently 529 bytes. A pure-Python construction checker evaluates the frozen weights only to catch transpose/serialization mistakes; on the primary probe it differs from the PyTorch reference by about `2.6e-9`. This checker is not counted as an inference-engine result.

## Trusted ONNX Runtime loader

Loader ID:

`vdnc.onnxruntime-portable-probe/v1`

Runtime family:

`ONNX Runtime/CPUExecutionProvider`

Before the OS sandbox closes the runtime filesystem, trusted loader code imports ONNX Runtime and executes a loader-owned tiny Identity ONNX model. This preloads native runtime/provider dependencies without parsing the application model.

After the Experiment-043 platform sandbox is active, the loader:

1. receives the exact file-backed verified artifact snapshot;
2. requires media type `application/onnx`;
3. opens the application model with `onnxruntime.InferenceSession(snapshot.path, providers=["CPUExecutionProvider"])`;
4. supplies the normalized float32 `[1,4]` input;
5. requires a finite float32 `[1,2]` result;
6. returns the same backend-neutral quantized capability digest used by Experiment 046.

The model artifact therefore remains subject to publisher/release authorization, artifact SHA-256 identity, cache attestation, read-only handoff, OS sandbox and runtime budget enforcement.

## Pre-ready loader failure fix

Experiment 047 uncovered a worker protocol bug independent of ONNX semantics. Native runtime preload happens before the child writes its `ready` marker. Previously, a preload-time `ArtifactLoaderError` could be collapsed by the parent into `isolated_worker_crashed`.

The parent now reads early worker result events and preserves `loader_error` as `artifact_loader_error`. On a development host where ONNX Runtime is absent, the resolver has been observed to:

- select the smaller cached ONNX candidate first;
- receive `artifact_loader_error` during preload;
- route that outcome to `fallback`;
- execute the trusted PyTorch candidate successfully.

This gives third-party runtime dependency failure the same explicit fallback semantics as other implementation failures.

## Frozen corpus and target-host result

Boundary corpus: 8 adversarial portability/fallback cases + 2 positive controls.

Frozen target-host result:

- engine-specific legacy: 8/8 portability/fallback failures;
- engine-independent resolver: 0/8 failures;
- positive false rejects: 0/2.

Runtime corpus: 10 cases.

Frozen target-host result:

- real PyTorch/ATen inference: 1/1;
- real ONNX Runtime inference: 1/1;
- PyTorch ↔ ONNX numeric-equivalence probes: 2/2 at `max_abs_diff <= 1e-6` and identical canonical capability digest;
- automatic engine selection/fallback: 5/5;
- untrusted ONNX implementation filtering: 1/1;
- no-engine pre-worker rejection: 1/1;
- external AI API calls: 0.

The ONNX real-inference case additionally requires:

- `native_inference_calls == 1`;
- `runtime_family == "ONNX Runtime/CPUExecutionProvider"`;
- `platform_sandbox_backend != "none"`;
- `artifact_rehash_bytes == 0` on the attested worker handoff.

## Target-Mac evidence (2026-09-12)

The target reproduction recorded:

- Python 3.14.6;
- PyTorch 2.12.1;
- ONNX Runtime 1.30.0;
- providers: `CoreMLExecutionProvider`, `AzureExecutionProvider`, `CPUExecutionProvider`;
- ONNX artifact: 529 bytes, IR 8 / opset 18;
- runtime families: PyTorch/ATen + ONNX Runtime/CPUExecutionProvider;
- platform sandbox: `darwin-seatbelt-experimental` (`available=True`, `kernel_enforced=True`);
- engine-specific legacy: 8/8 portability/fallback failures;
- engine-independent resolver: 0/8 failures, 0/2 false rejects;
- runtime corpus: 10/10;
- native engine controls: 2/2;
- PyTorch/ATen ↔ ONNX Runtime numeric equivalence: 2/2;
- automatic engine selection/fallback: 5/5;
- untrusted ONNX filtering: 1/1;
- no-engine pre-worker rejection: 1/1;
- external AI API calls: 0;
- Experiment 047 targeted tests: 11/11.

The development-container dependency-missing regression remains useful separately, but it is no longer the primary evidence for Experiment 047.

## Reproduction on target Mac

```bash
python3 -m pip install -r requirements-047.txt
python3 -m experiments.reproduce_experiment_047
```

Full historical regression:

```bash
python3 -m experiments.reproduce_experiment_047 --full-regression
```

The reproduction preflight requires:

- ONNX Runtime >= 1.30;
- `CPUExecutionProvider`;
- Experiment-043 platform sandbox available;
- PyTorch, NumPy and psutil.

## Claim boundary

The frozen target-Mac run supports the statement:

> VNC-VM can resolve one abstract neural capability across PyTorch/ATen and a separately maintained third-party ONNX Runtime engine while preserving verified artifact identity, sandboxed execution and automatic fallback.

It would **not** prove universal engine portability, numerical equivalence for arbitrary operators/models, GPU execution-provider isolation, CoreML/TensorRT/CUDA provider sandboxing, or large-model performance.
