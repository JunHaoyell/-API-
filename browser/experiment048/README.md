# Experiment 048 browser harness

This harness tests the browser deployment boundary that the native Experiment 047 does not cover:

- the application automatically acquires a verified ONNX model as a normal static web resource;
- no user file picker or manual model-download step is used;
- verified model bytes are persisted in the browser Origin Private File System (OPFS);
- ONNX Runtime Web executes the model locally through the WebAssembly execution provider;
- a warm browser profile can infer from OPFS without requesting `/model.onnx` again;
- corrupt cache is repaired only from bytes that match the pinned SHA-256;
- corrupt or unavailable source bytes fail before inference;
- the harness contains no remote `/api/infer` path.

Install the browser runtime dependency from the repository root:

```bash
npm install --prefix browser/experiment048
```

The Python reproduction script serves this directory and drives a real installed Chromium-family browser through Playwright. `localhost` is used because OPFS is a secure-context API.
