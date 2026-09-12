(() => {
  const state = {
    session: null,
    discovery: null,
    prepare: null,
    challenge: null,
  };

  const show = () => {
    const node = document.getElementById('result');
    if (node) node.textContent = JSON.stringify({
      discovery: state.discovery,
      prepare: state.prepare,
      challenge: state.challenge,
    }, null, 2);
  };

  async function discover() {
    const result = {
      chromeLanguageModel: {
        apiPresent: typeof globalThis.LanguageModel !== 'undefined',
        availability: 'unavailable',
        availabilityDefault: null,
        expectedInputs: [{type: 'text', languages: ['en']}],
        expectedOutputs: [{type: 'text', languages: ['en']}],
      },
      webnn: {
        apiPresent: !!(navigator.ml && typeof navigator.ml.createContext === 'function'),
        contextCreated: false,
      },
    };

    if (result.chromeLanguageModel.apiPresent) {
      try {
        try { result.chromeLanguageModel.availabilityDefault = await LanguageModel.availability(); } catch (e) { result.chromeLanguageModel.availabilityDefaultError = e?.message || String(e); }
        result.chromeLanguageModel.availability = await LanguageModel.availability({
          expectedInputs: result.chromeLanguageModel.expectedInputs,
          expectedOutputs: result.chromeLanguageModel.expectedOutputs,
        });
      } catch (error) {
        result.chromeLanguageModel.error = error?.message || String(error);
      }
    }

    if (result.webnn.apiPresent) {
      try {
        const context = await navigator.ml.createContext({powerPreference: 'default'});
        result.webnn.contextCreated = !!context;
        result.webnn.opSupportLimitsPresent = typeof context.opSupportLimits === 'function';
        if (typeof context.destroy === 'function') context.destroy();
      } catch (error) {
        result.webnn.error = error?.message || String(error);
      }
    }

    state.discovery = result;
    window.__EXP049_DISCOVERY__ = result;
    show();
    return result;
  }

  async function prepare() {
    if (typeof globalThis.LanguageModel === 'undefined') {
      state.prepare = {ok: false, reason: 'language_model_api_absent'};
      show();
      return state.prepare;
    }
    const availability = state.discovery?.chromeLanguageModel?.availability || await LanguageModel.availability({
      expectedInputs: [{type: 'text', languages: ['en']}],
      expectedOutputs: [{type: 'text', languages: ['en']}],
    });
    if (availability === 'unavailable') {
      state.prepare = {ok: false, reason: 'unavailable', availability};
      show();
      return state.prepare;
    }
    try {
      let progress = 0;
      const progressEvents = [];
      const userActivationAtCall = !!navigator.userActivation?.isActive;
      state.session = await LanguageModel.create({
        expectedInputs: [{type: 'text', languages: ['en']}],
        expectedOutputs: [{type: 'text', languages: ['en']}],
        monitor(m) {
          m.addEventListener('downloadprogress', (event) => {
            progress = Number(event.loaded || 0);
            progressEvents.push(progress);
          });
        },
      });
      let availabilityAfterCreate = null;
      try {
        availabilityAfterCreate = await LanguageModel.availability({
          expectedInputs: [{type: 'text', languages: ['en']}],
          expectedOutputs: [{type: 'text', languages: ['en']}],
        });
      } catch (_) {}
      state.prepare = {
        ok: true,
        availabilityBeforeCreate: availability,
        availabilityAfterCreate,
        downloadProgress: progress,
        downloadProgressEvents: progressEvents,
        contextWindow: Number(state.session.contextWindow || 0),
        userActivationAtCall,
      };
    } catch (error) {
      state.prepare = {ok: false, availabilityBeforeCreate: availability, error: error?.message || String(error)};
    }
    window.__EXP049_PREPARE__ = state.prepare;
    show();
    return state.prepare;
  }

  async function challenge() {
    if (!state.session) {
      state.challenge = {ok: false, reason: 'session_not_prepared'};
      show();
      return state.challenge;
    }
    const schema = {
      type: 'object',
      properties: {value: {type: 'integer'}},
      required: ['value'],
      additionalProperties: false,
    };
    try {
      const raw = await state.session.prompt(
        'Return the integer 7 in the required object. Do not add any other field.',
        {responseConstraint: schema},
      );
      const parsed = JSON.parse(raw);
      const schemaValid = parsed && Number.isInteger(parsed.value) && Object.keys(parsed).length === 1;
      const semanticValid = schemaValid && parsed.value === 7;
      state.challenge = {
        ok: schemaValid && semanticValid,
        schemaValid,
        semanticValid,
        output: parsed,
        contextWindow: Number(state.session.contextWindow || 0),
      };
    } catch (error) {
      state.challenge = {ok: false, error: error?.message || String(error)};
    }
    window.__EXP049_CHALLENGE__ = state.challenge;
    show();
    return state.challenge;
  }

  window.exp049Discover = discover;
  window.exp049Prepare = prepare;
  window.exp049Challenge = challenge;
  document.getElementById('prepare').addEventListener('click', prepare);
  document.getElementById('challenge').addEventListener('click', challenge);
  discover().catch((error) => {
    state.discovery = {fatal: error?.message || String(error)};
    show();
  });
})();
