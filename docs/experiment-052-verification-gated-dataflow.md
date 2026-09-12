# Experiment 052 — Verification-Gated Neural Dataflow

Experiment 051 proved a single provider-blind capability bytecode program can execute through an opaque lease and cannot return a neural value before verification. Experiment 052 asks the harder VM question: **can a neural output safely become another neural capability's input?**

The v0.2 dataflow ISA introduces explicit register references (`{"$ref":"%verified", "path":"..."}`) and a static taint lattice: `lease`, `raw`, `verified`. Only `verified` registers may appear in downstream invocation requests or relational verification rules. RAW neural outputs are blocked before any capability executes if they are wired into a later stage.

Runtime evidence records provider-blind value/request/verification digests and produces an `execution_graph_digest`. Provider IDs, model names, API surfaces and opaque lease handles are excluded from the public program and public execution result.

The canonical program composes two logical capability slots: integer extraction and integer transformation. Stage 1 produces `{value:Int}`, the VM verifies its structure, Stage 2 receives that verified object through a register reference, and Stage 2's `{result:Int}` is relationally verified to equal Stage 1's verified `value` before return.

Live mode uses the already provisioned Chrome platform language model when available. Both `cap.invoke` operations run while the browser context is offline. This is strong page-path local execution evidence, but it is not packet-level attestation of browser/OS service processes.

## R1 — capability-session isolation after target-host `kErrorUnknown`

The first target-Mac live attempt reached the real Chrome platform model but failed with `UnknownError: kErrorUnknown`. The original live adapter had collapsed both logical capability leases onto one conversational `LanguageModel` session and discarded lease identity. That was a measurement/runtime defect even if Chrome had accepted both calls: two independently bound capabilities should not accidentally share hidden conversational state.

R1 keeps the exact same v0.2 bytecode and program digest. It creates one platform session under user activation, forks two independent sessions with `LanguageModelSession.clone()` (with an independent-create fallback), destroys the base session, and only then switches the browser context offline. The privileged executor maps the producer capability lease to the producer session and the consumer lease to the consumer session. No provider/model/API identity enters bytecode.

R1 also makes live failures stage-addressable: diagnostics record whether the producer or consumer invocation failed, the browser exception name/message, session-isolation mode, and completed invocation records. This avoids treating an opaque provider error as evidence against the VM dataflow semantics.

Deterministic semantics remain unchanged: legacy 8/8 failures, hardened 0/8 failures, 21/21 enforcement, and the canonical program digest remains `c244cfb5afe3dcd8341e509654a41261b4bf2c4af500ae975a273484f185c40c`. R1 still requires a fresh target-host live pass before Experiment 052 can be frozen.



## R2 — execution-grade readiness attestation

R1's target-host rerun proved that producer/consumer session isolation alone was not sufficient: both isolated sessions existed with valid context windows, yet the first producer prompt failed with Chrome `UnknownError: kErrorUnknown`. This invalidates a hidden assumption in the earlier live probe: `availability == available` plus successful `LanguageModel.create()` is not equivalent to a capability being execution-ready.

R2 therefore makes readiness itself verification-driven. Before either application capability lease is injected into the VM, a disposable independent session must pass a schema-constrained semantic challenge while the browser context is offline. A failed readiness challenge executes zero VM capabilities and is classified as execution-readiness failure rather than neural-program verification failure.

R2 also removes two confounders without changing bytecode or verification semantics. Producer and consumer sessions are created independently instead of being cloned, and the structured-output call uses the same `responseConstraint` mode that already passed Experiment 051 (the schema is included in model context; `omitResponseConstraintInput` is not used). Finally, profile selection searches sibling Experiment 051/052 profiles and otherwise falls back to a stable `~/.vdnc-vm` profile so unpacking a new candidate directory does not silently force a new platform model provisioning cycle.

The canonical program digest remains `c244cfb5afe3dcd8341e509654a41261b4bf2c4af500ae975a273484f185c40c`.

## R2 target-host result — frozen for the stated claim

The R2 harness passed on the target Apple Silicon Mac using Chrome 152.0.7977.84. Chrome reported the platform language capability as `available`. A disposable independent session first completed the schema-constrained readiness challenge while the browser context was offline and returned `{"value": 7}`. Only after that attestation did the host inject the two opaque capability leases into the VM.

The unchanged canonical v0.2 program then executed exactly two neural invocations in independent sessions. The producer returned `{"value": 7}`; the VM verified that RAW value before resolving it into the consumer request; the consumer returned `{"result": 7}`; relational verification bound that result back to the verified producer value before `ret`. Both `cap.invoke` operations ran while the Playwright browser context was offline.

The public result is provider-blind and contains no provider, model, backend, API-surface, adapter or opaque-handle identity. It records:

- `verified: true` and output `{"result": 7}`;
- two capability invocations in `producer`, `consumer` order;
- program digest `c244cfb5afe3dcd8341e509654a41261b4bf2c4af500ae975a273484f185c40c`;
- execution graph digest `db96e8501cd21da5bc917bf9f0cb5f57cd39d1cdfd8ef8047732120b5a0d75d5`;
- verification chain digest `2f2b167898e951708aaabfdfc4fe2c1458e74f33ebbf02f7312d94fb29caddec`.

No external page request was observed and no external AI API was called. The exact evidence is stored in `reproduction-052/live-capability-dataflow.json`. The full project regression is 450/450 with one expected conditional skip because ONNX Runtime is installed.

Experiment 052 is therefore frozen for this claim: provider-blind neural bytecode can compose two real local platform-model capabilities while allowing only verified values to cross the neural-stage boundary. The evidence establishes browser-context offline execution on one macOS host. It does not establish packet-level isolation of browser or OS service processes, hardware attestation, or empirical cross-OS portability.
