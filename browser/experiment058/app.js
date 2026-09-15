(() => {
  const state = { discovery: null, prepare: null, readinessSession: null, session: null, calls: [] };
  const expectedInputs = [{type: 'text', languages: ['en']}];
  const expectedOutputs = [{type: 'text', languages: ['en']}];
  const schema = {
    type: 'object',
    properties: {label: {type: 'string', enum: ['positive', 'negative']}},
    required: ['label'],
    additionalProperties: false,
  };
  const show = () => {
    const el = document.getElementById('result');
    if (el) el.textContent = JSON.stringify({discovery: state.discovery, prepare: state.prepare, calls: state.calls}, null, 2);
  };

  async function discover() {
    const record = {apiPresent: typeof globalThis.LanguageModel !== 'undefined', availability: 'unavailable'};
    if (record.apiPresent) {
      try { record.availability = await LanguageModel.availability({expectedInputs, expectedOutputs}); }
      catch (e) { record.error = e?.message || String(e); }
    }
    state.discovery = record; window.__EXP058_DISCOVERY__ = record; show();
    return record;
  }

  async function prepare() {
    const before = state.discovery?.availability || 'unavailable';
    const record = {ok: false, availabilityBeforeCreate: before};
    if (before === 'unavailable') {
      record.reason = 'unavailable';
      state.prepare = record; window.__EXP058_PREPARE__ = record; show();
      return record;
    }
    try {
      const progress = [];
      state.readinessSession = await LanguageModel.create({
        expectedInputs, expectedOutputs,
        monitor(m) { m.addEventListener('downloadprogress', e => progress.push(Number(e.loaded || 0))); },
      });
      state.session = await LanguageModel.create({expectedInputs, expectedOutputs});
      record.ok = true;
      record.downloadProgressEvents = progress;
      record.availabilityAfterCreate = await LanguageModel.availability({expectedInputs, expectedOutputs});
      record.contextWindow = Number(state.session.contextWindow || 0);
    } catch (e) {
      record.errorName = e?.name || null;
      record.error = e?.message || String(e);
    }
    state.prepare = record; window.__EXP058_PREPARE__ = record; show();
    return record;
  }

  async function classify(text, readiness = false) {
    const session = readiness ? state.readinessSession : state.session;
    if (!session) throw new Error('sentiment_session_not_prepared');
    const prompt = [
      'Classify the sentiment of this short English review.',
      'Use positive or negative only. Return one JSON object with exactly the label field.',
      `REVIEW_JSON=${JSON.stringify(String(text))}`,
    ].join('\n');
    const record = {readiness, text: String(text)};
    try {
      const raw = await session.prompt(prompt, {responseConstraint: schema});
      const parsed = JSON.parse(raw);
      if (!parsed || !['positive', 'negative'].includes(parsed.label) || Object.keys(parsed).length !== 1) {
        throw new Error('sentiment_schema_mismatch');
      }
      record.label = parsed.label;
      record.ok = true;
      state.calls.push(record); show();
      return parsed.label;
    } catch (e) {
      record.ok = false;
      record.errorName = e?.name || null;
      record.error = e?.message || String(e);
      state.calls.push(record); show();
      throw e;
    }
  }

  async function readiness() {
    const controls = [
      {text: 'i love this excellent lesson', expected: 'positive'},
      {text: 'i hated this awful lesson', expected: 'negative'},
    ];
    const results = [];
    for (const control of controls) {
      try {
        const label = await classify(control.text, true);
        results.push({...control, label, passed: label === control.expected});
      } catch (e) {
        results.push({...control, passed: false, error: e?.message || String(e)});
      }
    }
    try { state.readinessSession.destroy(); } catch (_) {}
    state.readinessSession = null;
    return {passed: results.every(row => row.passed), results};
  }

  window.exp058Discover = discover;
  window.exp058Prepare = prepare;
  window.exp058Readiness = readiness;
  window.exp058Classify = text => classify(text, false);
  window.exp058Diagnostics = () => ({discovery: state.discovery, prepare: state.prepare, calls: state.calls});
  document.getElementById('prepare').addEventListener('click', prepare);
  discover().catch(e => { state.discovery = {fatal: e?.message || String(e)}; show(); });
})();
