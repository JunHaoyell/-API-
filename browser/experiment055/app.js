(() => {
  const state = {
    baseSession: null,
    readinessSession: null,
    sessions: { left: null, right: null, consumer: null },
    discovery: null,
    prepare: null,
    invokes: [],
    activeInvokes: 0,
    maxConcurrentInvokes: 0,
    deadlineBatches: [],
  };
  const expectedInputs = [{type: 'text', languages: ['en']}];
  const expectedOutputs = [{type: 'text', languages: ['en']}];
  const show = () => {
    const el = document.getElementById('result');
    if (el) el.textContent = JSON.stringify({discovery: state.discovery, prepare: state.prepare, invokes: state.invokes}, null, 2);
  };

  async function discover() {
    const out = {apiPresent: typeof globalThis.LanguageModel !== 'undefined', availability: 'unavailable'};
    if (out.apiPresent) {
      try { out.availability = await LanguageModel.availability({expectedInputs, expectedOutputs}); }
      catch (e) { out.error = e?.message || String(e); }
    }
    state.discovery = out; window.__EXP055_DISCOVERY__ = out; show(); return out;
  }

  async function prepare() {
    const before = state.discovery?.availability || 'unavailable';
    if (typeof globalThis.LanguageModel === 'undefined' || before === 'unavailable') {
      state.prepare = {ok: false, availabilityBeforeCreate: before, reason: 'unavailable'};
      window.__EXP055_PREPARE__ = state.prepare; show(); return state.prepare;
    }
    const progressEvents = [];
    try {
      const userActivationAtCall = !!navigator.userActivation?.isActive;
      state.baseSession = await LanguageModel.create({
        expectedInputs, expectedOutputs,
        monitor(m) { m.addEventListener('downloadprogress', e => progressEvents.push(Number(e.loaded || 0))); },
      });

      // Experiment 055: creation/provisioning is NOT execution-grade attestation.
      // Keep a disposable readiness session plus three independently-created capability
      // sessions.  We deliberately avoid clone() here so a clone implementation/state
      // bug cannot be confused with VDNC multi-capability dataflow semantics.
      try { state.baseSession.destroy(); } catch (_) {}
      state.baseSession = null;

      state.readinessSession = await LanguageModel.create({expectedInputs, expectedOutputs});
      state.sessions.left = await LanguageModel.create({expectedInputs, expectedOutputs});
      state.sessions.right = await LanguageModel.create({expectedInputs, expectedOutputs});
      state.sessions.consumer = await LanguageModel.create({expectedInputs, expectedOutputs});

      let after = null;
      try { after = await LanguageModel.availability({expectedInputs, expectedOutputs}); } catch (_) {}
      state.prepare = {
        ok: true,
        availabilityBeforeCreate: before,
        availabilityAfterCreate: after,
        userActivationAtCall,
        downloadProgressEvents: progressEvents,
        sessionIsolation: true,
        isolationMode: 'independent-create',
        constraintMode: 'schema-in-context',
        readinessContextWindow: Number(state.readinessSession?.contextWindow || 0),
        leftContextWindow: Number(state.sessions.left?.contextWindow || 0),
        rightContextWindow: Number(state.sessions.right?.contextWindow || 0),
        consumerContextWindow: Number(state.sessions.consumer?.contextWindow || 0),
      };
    } catch (e) {
      state.prepare = {
        ok: false,
        availabilityBeforeCreate: before,
        errorName: e?.name || null,
        error: e?.message || String(e),
      };
    }
    window.__EXP055_PREPARE__ = state.prepare; show(); return state.prepare;
  }

  function schemaForShape(shape) {
    const properties = {};
    const required = [];
    for (const [key, kind] of Object.entries(shape || {})) {
      required.push(key);
      if (kind === 'integer') properties[key] = {type: 'integer'};
      else if (kind === 'number') properties[key] = {type: 'number'};
      else if (kind === 'boolean') properties[key] = {type: 'boolean'};
      else properties[key] = {type: 'string'};
    }
    return {type: 'object', properties, required, additionalProperties: false};
  }

  async function readinessChallenge() {
    const session = state.readinessSession;
    const record = {ok: false, stage: 'readiness', constraintMode: 'schema-in-context'};
    if (!session) {
      record.error = 'readiness_session_not_prepared';
      state.invokes.push(record); show();
      return record;
    }
    const responseConstraint = {
      type: 'object',
      properties: {value: {type: 'integer'}},
      required: ['value'],
      additionalProperties: false,
    };
    try {
      const raw = await session.prompt(
        'VDNC execution-readiness challenge. Return the integer 7 in the value field.',
        {responseConstraint},
      );
      const parsed = JSON.parse(raw);
      record.output = parsed;
      record.ok = !!parsed && parsed.value === 7 && Object.keys(parsed).length === 1;
      if (!record.ok) record.error = 'readiness_semantic_mismatch';
    } catch (e) {
      record.errorName = e?.name || null;
      record.error = e?.message || String(e);
      record.stack = e?.stack || null;
    }
    state.invokes.push(record); show();
    try { state.readinessSession.destroy(); } catch (_) {}
    state.readinessSession = null;
    return record;
  }

  async function invoke(stage, request, signal = null) {
    const session = state.sessions?.[stage];
    if (!session) throw new Error(`capability_session_not_prepared:${stage}`);
    const payload = request?.payload || {};
    const responseConstraint = schemaForShape(payload.response_shape || {value: 'integer'});
    let prompt = String(payload.prompt || '');
    if (payload.input !== undefined) {
      prompt += `\nVERIFIED_VM_INPUT_JSON=${JSON.stringify(payload.input)}`;
    }

    const record = {
      ok: false,
      stage,
      requestShape: Object.keys(payload.response_shape || {}),
      inputPresent: payload.input !== undefined,
    };
    state.activeInvokes += 1;
    state.maxConcurrentInvokes = Math.max(state.maxConcurrentInvokes, state.activeInvokes);
    try {
      // Use the known-good Chrome structured-output path already proven by
      // Experiment 051: responseConstraint with the schema included in model context.
      // R2 intentionally removes the schema-omission option as a confounding variable.
      const options = {responseConstraint};
      if (signal) options.signal = signal;
      const raw = await session.prompt(prompt, options);
      const parsed = JSON.parse(raw);
      record.ok = true;
      record.output = parsed;
      state.invokes.push(record); show();
      return parsed;
    } catch (e) {
      record.errorName = e?.name || null;
      record.error = e?.message || String(e);
      record.stack = e?.stack || null;
      state.invokes.push(record); show();
      throw e;
    } finally {
      state.activeInvokes -= 1;
    }
  }

  async function invokeMany(entries) {
    const pairs = await Promise.all(entries.map(async entry => [
      entry.name,
      await invoke(entry.stage, entry.request),
    ]));
    return Object.fromEntries(pairs);
  }

  async function invokeManyDeadline(entries, deadlineMs, fenceToken) {
    const controllers = new Map(entries.map(entry => [entry.name, new AbortController()]));
    let expired = false;
    const timer = setTimeout(() => {
      expired = true;
      for (const controller of controllers.values()) controller.abort('vdnc_parallel_deadline');
    }, deadlineMs);
    const settled = await Promise.allSettled(entries.map(async entry => [
      entry.name,
      await invoke(entry.stage, entry.request, controllers.get(entry.name).signal),
    ]));
    clearTimeout(timer);
    const outputs = {};
    const errors = {};
    const timedOut = [];
    settled.forEach((item, index) => {
      const name = entries[index].name;
      if (item.status === 'fulfilled') outputs[name] = item.value[1];
      else if (expired) timedOut.push(name);
      else errors[name] = item.reason?.name || 'BrowserInvokeError';
    });
    const record = {deadlineMs, expired, timedOut: [...timedOut], outputNames: Object.keys(outputs)};
    state.deadlineBatches.push(record); show();
    return {fence_token: fenceToken, outputs, errors, timed_out: timedOut};
  }

  window.exp055Discover = discover;
  window.exp055Prepare = prepare;
  window.exp055ReadinessChallenge = readinessChallenge;
  window.exp055Invoke = invoke;
  window.exp055InvokeMany = invokeMany;
  window.exp055InvokeManyDeadline = invokeManyDeadline;
  window.exp055Diagnostics = () => ({
    discovery: state.discovery,
    prepare: state.prepare,
    invokes: state.invokes,
    sessionsReady: {
      readiness: !!state.readinessSession,
      left: !!state.sessions.left,
      right: !!state.sessions.right,
      consumer: !!state.sessions.consumer,
    },
    maxConcurrentInvokes: state.maxConcurrentInvokes,
    deadlineBatches: state.deadlineBatches,
  });
  document.getElementById('prepare').addEventListener('click', prepare);
  discover().catch(e => { state.discovery = {fatal: e?.message || String(e)}; show(); });
})();
