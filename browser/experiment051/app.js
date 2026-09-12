(() => {
  const state = { session: null, discovery: null, prepare: null, lastInvoke: null };
  const expectedInputs = [{type: 'text', languages: ['en']}];
  const expectedOutputs = [{type: 'text', languages: ['en']}];
  const show = () => {
    const el = document.getElementById('result');
    if (el) el.textContent = JSON.stringify({discovery: state.discovery, prepare: state.prepare, lastInvoke: state.lastInvoke}, null, 2);
  };

  async function discover() {
    const out = {apiPresent: typeof globalThis.LanguageModel !== 'undefined', availability: 'unavailable'};
    if (out.apiPresent) {
      try {
        out.availability = await LanguageModel.availability({expectedInputs, expectedOutputs});
      } catch (e) {
        out.error = e?.message || String(e);
      }
    }
    state.discovery = out;
    window.__EXP051_DISCOVERY__ = out;
    show();
    return out;
  }

  async function prepare() {
    const before = state.discovery?.availability || 'unavailable';
    if (typeof globalThis.LanguageModel === 'undefined' || before === 'unavailable') {
      state.prepare = {ok: false, availabilityBeforeCreate: before, reason: 'unavailable'};
      window.__EXP051_PREPARE__ = state.prepare; show(); return state.prepare;
    }
    const progressEvents = [];
    try {
      const userActivationAtCall = !!navigator.userActivation?.isActive;
      state.session = await LanguageModel.create({
        expectedInputs, expectedOutputs,
        monitor(m) { m.addEventListener('downloadprogress', e => progressEvents.push(Number(e.loaded || 0))); },
      });
      let after = null;
      try { after = await LanguageModel.availability({expectedInputs, expectedOutputs}); } catch (_) {}
      state.prepare = {
        ok: true,
        availabilityBeforeCreate: before,
        availabilityAfterCreate: after,
        userActivationAtCall,
        downloadProgressEvents: progressEvents,
        contextWindow: Number(state.session.contextWindow || 0),
      };
    } catch (e) {
      state.prepare = {ok: false, availabilityBeforeCreate: before, error: e?.message || String(e)};
    }
    window.__EXP051_PREPARE__ = state.prepare; show(); return state.prepare;
  }

  async function invoke(request) {
    if (!state.session) throw new Error('capability_session_not_prepared');
    const payload = request?.payload || {};
    const responseConstraint = {
      type: 'object',
      properties: {value: {type: 'integer'}},
      required: ['value'],
      additionalProperties: false,
    };
    const raw = await state.session.prompt(String(payload.prompt || ''), {responseConstraint});
    const parsed = JSON.parse(raw);
    state.lastInvoke = {ok: true, output: parsed}; show();
    return parsed;
  }

  window.exp051Discover = discover;
  window.exp051Prepare = prepare;
  window.exp051Invoke = invoke;
  document.getElementById('prepare').addEventListener('click', prepare);
  discover().catch(e => { state.discovery = {fatal: e?.message || String(e)}; show(); });
})();
