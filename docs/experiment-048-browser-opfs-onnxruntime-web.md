# Experiment 048 — Browser Zero-Click Model Acquisition + OPFS + ONNX Runtime Web

## Status

**Candidate implementation complete; deterministic boundary/static tests complete; real target-browser reproduction required before freeze.**

Experiment 047 froze a real third-party native inference engine on the target Mac. It still does not answer the browser deployment question that motivated this research: can a normal web app make a local model available without an explicit user download/install step, persist it privately, and run inference locally without a remote AI API?

Experiment 048 moves the same frozen 529-byte ONNX model into a Chromium browser path using `onnxruntime-web` 1.29.0 with the WebAssembly execution provider and the browser Origin Private File System (OPFS).

## Research question

Can a browser application provide this behavior:

1. the user opens the web app normally;
2. if the exact model is absent, the app fetches model bytes as a static resource without a file picker;
3. the app verifies exact size + SHA-256 before the model enters the executable OPFS cache;
4. ONNX Runtime Web/WASM executes the verified model locally in the browser;
5. after browser restart, a valid OPFS copy avoids another model request;
6. corrupted cache is repaired only from verified source bytes;
7. corrupted/unavailable source fails before inference; and
8. no remote `/api/infer` or equivalent AI inference endpoint is used?

This is the practical distinction the project needs: **no manual model download** is achievable, but **zero network bytes on first use is not**. On a cold browser profile, model bytes still have to reach the device from the application/CDN/package source unless they were already shipped with the browser/app.

## Browser architecture

The candidate harness lives under `browser/experiment048/`.

The page loads three ordinary application assets:

- `/config.js` — pinned model identity (size/SHA-256) and default probe input;
- `/vendor/ort.min.js` plus its WASM assets — ONNX Runtime Web runtime code;
- `/app.js` — acquisition/cache/inference control logic.

The ONNX model is **not** embedded in the page. It is exposed as `/model.onnx` only when the browser needs a cold acquisition or repair.

### Cold path

1. Open OPFS with `navigator.storage.getDirectory()`.
2. Read `vdnc-exp048-model.onnx` if present.
3. Check exact size and SHA-256 with WebCrypto.
4. If absent/invalid, fetch `/model.onnx` as a static resource.
5. Verify candidate size/SHA-256 in memory.
6. Only then write it into OPFS.
7. Re-read and re-hash the committed OPFS bytes.
8. Create `ort.InferenceSession` from those verified bytes with `executionProviders: ['wasm']`.
9. Run the same 4→6→2 ONNX graph used by Experiment 047.

No browser file picker is used. The user does not choose a `.onnx` file and does not install a model package manually.

### Warm path

A warm browser profile re-opens the OPFS object, verifies it, and creates the local ONNX Runtime Web session without requesting `/model.onnx` again. The target enforcement corpus explicitly repeats this with the model source configured unavailable.

## Frozen candidate model identity

The browser uses the exact Experiment-047 ONNX artifact:

- bytes: `529`;
- SHA-256: `4f7cd9e4e9bb9fbcfca9f849c7147edebc03143f38577545d4ecb433930ba7c1`;
- graph: `MatMul → Add → Tanh → MatMul → Add`;
- input: float32 `[1,4]`;
- output: float32 `[1,2]`.

The default browser input is the same normalized token-id probe `[101, 7592, 2088, 102] / 65535` used by Experiment 047. Browser output must match the frozen reference within `1e-5` max absolute difference.

## Boundary corpus

The deterministic boundary corpus has 8 adversarial cases + 2 positive controls.

The deliberately weak legacy browser integration:

- requires a user file picker;
- re-fetches the model on warm use;
- can execute corrupted cached/source bytes;
- fails when the source disappears even if a previous copy existed; and
- may fall back to remote inference.

The hardened candidate instead requires automatic origin acquisition, content verification, OPFS persistence, repair/fail-closed behavior, zero warm model fetch, and no remote AI inference fallback.

Expected candidate result:

- legacy: 8/8 adversarial failures;
- hardened: 0/8 failures;
- positive-control false rejects: 0/2.

## Real-browser enforcement corpus

The target Chromium run contains 10 cases:

1. cold OPFS acquisition + local ONNX inference;
2. browser restart with zero model request;
3. browser restart with source unavailable and zero model request;
4. corrupted OPFS cache repaired from a valid source;
5. corrupted cache + unavailable source fails before inference;
6. same-size source tamper rejected by SHA-256 before inference;
7. truncated source rejected by size before inference;
8. different inputs produce different locally computed outputs and match the frozen reference;
9. ONNX Runtime Web/WASM local inference control; and
10. remote AI inference request count remains zero.

The runner uses a persistent Chromium profile so OPFS survives an actual browser-context restart rather than only a page reload.

## Reproduction on target Mac

From the repository root:

```bash
python3 -m pip install -r requirements-048.txt
npm install --prefix browser/experiment048
python3 -m experiments.reproduce_experiment_048
```

To repeat all previous Experiment-047/historical regression as well:

```bash
python3 -m experiments.reproduce_experiment_048 --full-regression
```

The browser runner searches for Chrome, Chromium, or Edge. A custom executable can be provided with:

```bash
EXP048_BROWSER="/path/to/browser" python3 -m experiments.reproduce_experiment_048
```

## Development-container evidence

The current development container can validate:

- exact ONNX identity generation;
- browser JavaScript syntax;
- absence of a remote inference endpoint in application code;
- fixture transport modes (good/corrupt/truncated/offline);
- the 8+2 deterministic boundary corpus; and
- all non-browser unit tests.

The container's installed Chromium is policy-blocked from navigating even to localhost (`ERR_BLOCKED_BY_ADMINISTRATOR`), so a real OPFS + ONNX Runtime Web result is **not** claimed here. The target browser must execute the enforcement corpus before 048 can freeze.

## Claim boundary

A successful target-browser run would support this statement:

> A web application can make a verified ONNX model available with no explicit user download/file-picker step, persist it in origin-private browser storage, reuse it across browser restarts, and perform inference locally through ONNX Runtime Web/WASM with zero remote AI inference API calls.

It would **not** mean that the first use transfers zero bytes. The model and runtime assets still have to be delivered to the browser somehow. It also does not yet prove:

- multi-GB browser model performance;
- streaming/resumable OPFS publication without buffering the complete model in memory;
- Service Worker app-shell offline boot;
- cross-tab single-flight / Web Locks correctness;
- storage-eviction resistance or durable quota guarantees;
- WebGPU/WebNN GPU isolation or VRAM accounting;
- Safari/Firefox parity;
- browser-side signed publisher/release-chain verification; or
- production LLM quality/latency.

Those are subsequent experiments, with multi-GB streaming OPFS and WebGPU/real LLM execution being the most relevant next targets after 048 is frozen.
