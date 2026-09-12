(() => {
  const state = {
    modelFetches: 0,
    remoteInferenceApiCalls: 0,
    inferenceCalls: 0,
  };

  const done = (result) => {
    const finalResult = {...result, counters: {...state}};
    window.__EXP048_RESULT__ = finalResult;
    window.__EXP048_DONE__ = true;
    const node = document.getElementById('result');
    if (node) node.textContent = JSON.stringify(finalResult, null, 2);
  };

  const fail = (error, extra = {}) => {
    const message = error && error.message ? error.message : String(error);
    done({ok: false, error: message, ...extra});
  };

  const hex = (buffer) => Array.from(new Uint8Array(buffer))
    .map((value) => value.toString(16).padStart(2, '0')).join('');

  const sha256 = async (buffer) => hex(await crypto.subtle.digest('SHA-256', buffer));

  const opfsRoot = async () => {
    if (!navigator.storage || typeof navigator.storage.getDirectory !== 'function') {
      throw new Error('opfs_unavailable');
    }
    return navigator.storage.getDirectory();
  };

  const readCache = async (name) => {
    const root = await opfsRoot();
    try {
      const handle = await root.getFileHandle(name);
      return await (await handle.getFile()).arrayBuffer();
    } catch (error) {
      if (error && error.name === 'NotFoundError') return null;
      throw error;
    }
  };

  const writeCache = async (name, bytes) => {
    const root = await opfsRoot();
    const handle = await root.getFileHandle(name, {create: true});
    const writable = await handle.createWritable();
    await writable.write(bytes);
    await writable.close();
  };

  const deleteCache = async (name) => {
    const root = await opfsRoot();
    try {
      await root.removeEntry(name);
    } catch (error) {
      if (!error || error.name !== 'NotFoundError') throw error;
    }
  };

  const validateModel = async (bytes, config) => {
    if (!(bytes instanceof ArrayBuffer)) return {valid: false, reason: 'not_array_buffer'};
    if (bytes.byteLength !== config.modelSize) {
      return {valid: false, reason: `size:${bytes.byteLength}`};
    }
    const digest = await sha256(bytes);
    if (digest !== config.modelSha256) {
      return {valid: false, reason: `sha256:${digest}`};
    }
    return {valid: true, digest};
  };

  const fetchModel = async (sourceMode) => {
    state.modelFetches += 1;
    const response = await fetch(`/model.onnx?source=${encodeURIComponent(sourceMode)}`, {cache: 'no-store'});
    if (!response.ok) throw new Error(`model_fetch_failed:${response.status}`);
    return response.arrayBuffer();
  };

  const parseInput = (config, params) => {
    const raw = params.get('input');
    if (!raw) return config.defaultInput.map(Number);
    const values = raw.split(',').map(Number);
    if (values.length !== 4 || values.some((value) => !Number.isFinite(value))) {
      throw new Error('invalid_input');
    }
    return values;
  };

  const run = async () => {
    const config = window.EXP048_CONFIG;
    if (!config) throw new Error('config_missing');
    if (!window.ort || !ort.InferenceSession || !ort.Tensor) throw new Error('onnxruntime_web_missing');

    // Keep the reference path deterministic and broadly compatible. This is
    // a browser-local WASM inference test, not a WebGPU performance claim.
    ort.env.wasm.numThreads = 1;
    ort.env.wasm.proxy = false;
    ort.env.wasm.wasmPaths = '/vendor/';

    const params = new URLSearchParams(location.search);
    const sourceMode = params.get('source') || 'good';
    const cacheAction = params.get('cache') || 'keep';
    const cacheName = config.cacheName;

    if (cacheAction === 'delete') {
      await deleteCache(cacheName);
    } else if (cacheAction === 'corrupt') {
      await writeCache(cacheName, new Uint8Array([1, 2, 3, 4, 5]).buffer);
    } else if (cacheAction !== 'keep') {
      throw new Error(`unknown_cache_action:${cacheAction}`);
    }

    let bytes = await readCache(cacheName);
    const hadCache = bytes !== null;
    let validation = bytes ? await validateModel(bytes, config) : {valid: false, reason: 'missing'};
    let acquired = false;
    let repaired = false;

    if (!validation.valid) {
      const candidate = await fetchModel(sourceMode);
      const candidateValidation = await validateModel(candidate, config);
      if (!candidateValidation.valid) {
        throw new Error(`model_integrity_failed:${candidateValidation.reason}`);
      }

      // Only verified bytes enter the executable OPFS namespace.
      await writeCache(cacheName, candidate);
      const committed = await readCache(cacheName);
      const committedValidation = committed ? await validateModel(committed, config) : {valid: false, reason: 'missing_after_write'};
      if (!committedValidation.valid) {
        throw new Error(`opfs_commit_verification_failed:${committedValidation.reason}`);
      }
      bytes = committed;
      validation = committedValidation;
      acquired = true;
      repaired = hadCache;
    }

    const input = parseInput(config, params);
    const session = await ort.InferenceSession.create(new Uint8Array(bytes), {
      executionProviders: ['wasm'],
      graphOptimizationLevel: 'all',
    });
    const tensor = new ort.Tensor('float32', Float32Array.from(input), [1, 4]);
    state.inferenceCalls += 1;
    const outputs = await session.run({input: tensor});
    const output = Array.from(outputs.output.data, Number);
    await session.release();

    if (output.length !== 2 || output.some((value) => !Number.isFinite(value))) {
      throw new Error('unexpected_output');
    }

    done({
      ok: true,
      runtimeFamily: 'ONNX Runtime Web/WASM',
      sourceMode,
      cacheAction,
      opfsAvailable: true,
      secureContext: window.isSecureContext,
      hadCache,
      cacheValidBeforeAcquisition: !acquired,
      acquired,
      repaired,
      modelDigest: validation.digest,
      modelSize: bytes.byteLength,
      input,
      output,
      manualFilePickerUsed: false,
    });
  };

  run().catch((error) => fail(error, {
    runtimeFamily: 'ONNX Runtime Web/WASM',
    manualFilePickerUsed: false,
  }));
})();
