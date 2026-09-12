# Experiment 035 — Real Neural Capability Execution

## Question

Can the VNC-VM execute a **real learned neural model** end to end, rather than only deterministic JSON-program artifacts, while preserving the verification/distribution boundaries established in Experiments 021–034?

Experiment 035 is a phase transition rather than another security-boundary extension. The target property is:

> an application requests an abstract capability; the user's cache initially has no model; VNC-VM acquires exact model artifacts, verifies/persists/publishes them, executes a learned neural forward pass, validates the output, and can later run from cache without an AI API or manual model installation.

## Reference neural model

035 intentionally uses a tiny self-contained sentiment classifier so the experiment is deterministic and runnable without a large ML framework.

- architecture: bag-of-words → 8-unit `tanh` hidden layer → 2 output logits;
- input features: 64 learned/frozen vocabulary features;
- labels: `negative`, `positive`;
- learned model artifact: `models/experiment-035/tiny-sentiment-mlp.json`;
- tokenizer artifact: `models/experiment-035/tiny-sentiment-tokenizer.json`;
- model SHA-256: `sha256:2205b63653e20ab274ef9ab32d11b78965b97774ac49a296a04f968695532fd0`;
- tokenizer SHA-256: `sha256:3a05f629597d822d6a0632dee0433eb258a2fcdd301734258cf2e129d261d767`.

The weights were trained deterministically from the frozen dataset in `training-data.json`; `train_tiny_sentiment_mlp.py` records the training recipe. The runtime does **not** need NumPy or PyTorch: the trusted loader performs the frozen matrix/tanh forward pass using Python numeric operations. This is a real neural computation, but it is deliberately not a model-quality benchmark.

## New runtime pieces

### 1. Declared remote implementation registration

`CapabilityRegistry.register_declared_artifact_bundle_implementation()` registers an exact `ImplementationManifest` from artifact descriptors **without preinstalling their bytes**. This is the missing product-oriented registration path: knowledge of the allowed model identity is distinct from possession of the model.

### 2. Real neural loader

`vdnc.mlp-text-classifier/v1` requires exactly:

- one `model` artifact;
- one `tokenizer` artifact.

It strictly parses both verified snapshots, constructs the binary bag-of-words vector, evaluates the learned hidden layer and output logits, and returns the winning label. `neural_inference_calls` increments only after an actual successful forward pass.

### 3. Built-in neural capability contract

The abstract capability is `neural.sentiment.classify` with:

- input schema `vdnc.sentiment-text/v1`;
- output schema `vdnc.sentiment-label/v1`;
- verifier profile `vdnc.acceptance/v1`.

The concrete implementation remains `neural.sentiment.tiny-mlp`; the application contract is therefore still model-independent.

## End-to-end path exercised

The cold-start experiment uses the existing security/distribution layers rather than bypassing them:

```text
TaskProgram capability request
→ Capability Manifest / Schema / Verifier binding
→ Ed25519 Publisher Manifest Chain
→ Signed Release Freshness check
→ Implementation Manifest
→ empty PersistentArtifactStore
→ real localhost HTTP GET for model + tokenizer
→ SHA-256 / size verification
→ crash-safe committed cache
→ atomic bundle generation publication
→ verified immutable snapshots
→ real MLP forward pass
→ output Schema
→ verifier acceptance
→ Verified Capability Result
```

There are zero external AI API calls.

## Frozen evaluation

Eight held-out phrases are frozen in `training-data.json` (four positive, four negative).

Observed result:

- correct: **8/8**;
- neural inference calls: **8/8**;
- cold-start HTTP requests: **2** total (model + tokenizer);
- artifact acquisitions: **2**;
- artifact commits: **2**;
- bundle publications: **1**;
- signed release floor after execution: **1**;
- external AI API calls: **0**.

Only the first request acquires model bytes. The remaining seven evaluations reuse committed content.

## Lifecycle scenarios

Six lifecycle scenarios all pass:

1. **Cold start** — empty cache automatically acquires two artifacts and performs one neural inference.
2. **Warm cache** — a second capability request performs zero additional HTTP requests.
3. **Offline restart** — a newly constructed registry/store instance with no source configured still executes from the persistent cache.
4. **Tampered cache, offline** — model digest failure stops before neural inference (`artifact_integrity_failed`).
5. **Tampered cache, source available** — only the damaged model artifact is reacquired and committed; tokenizer remains reused.
6. **Publisher revoked after caching** — cached bytes and active bundle do not bypass current publisher trust; execution stops before neural inference with `publisher_key_revoked`.

A unit test also swaps the learned output-neuron weights: the same positive input flips to `negative`. This establishes that the label is produced by the frozen learned weights, not hardcoded loader behavior.

## What 035 proves

035 is the first experiment in the project that proves all of the following simultaneously:

- an artifact-backed capability can be registered without locally installing the model;
- the VM can automatically acquire the model at first use;
- the bytes actually consumed by the loader are the verified artifact snapshots;
- the loader performs a genuine learned neural forward pass;
- output still passes the existing Schema/verifier boundary;
- persistent cache survives a registry/process-style restart and supports offline inference;
- artifact integrity and publisher revocation still gate execution before inference;
- no external AI API is required.

## What 035 does not prove

035 deliberately does **not** claim production-ready local LLM execution.

The reference network is tiny and custom-formatted. It does not yet establish:

- standard GGUF / safetensors / ONNX model compatibility;
- Transformer/LLM text generation;
- WebGPU/WebNN/MLX/llama.cpp execution;
- public Internet model acquisition from Hugging Face/CDN;
- multi-hundred-MB or multi-GB download/mmap performance;
- device/RAM/VRAM capability selection;
- browser OPFS/IndexedDB persistence;
- IELTS-quality grading or language-generation quality.

The next phase should therefore integrate a **standard public pretrained model format/runtime**, keeping the same VNC-VM manifest/acquisition/verification path rather than reverting to manual model installation.

## Reproduce

```bash
python3 -m experiments.reproduce_experiment_035
```

Expected headline metrics:

```text
frozen neural eval: 8/8
neural inference calls: 8/8
cold-start HTTP requests: 2
artifact commits: 2
bundle publications: 1
warm-cache extra HTTP: 0
offline restart HTTP: 0
tampered offline: artifact_integrity_failed, inference=0
publisher revoked: publisher_key_revoked, inference=0
external AI API calls: 0
all unit tests: OK
```
