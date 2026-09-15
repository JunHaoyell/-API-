# Experiment 061 — Durable Application Session Boundary

Experiments 051–060 proved execution and verification properties by calling VM objects from research scripts. A desktop application needs another boundary: it must survive process restarts, avoid duplicate work, and never display an output that was still RAW when execution failed. Experiment 061 adds `DurableAppSessionStore` as that boundary.

Each submission freezes the complete Capability ISA program digest under a caller-provided idempotency key. Repeating the same key and program returns the original task; reusing the key for different bytecode fails. State transitions are atomically persisted as `queued → running → completed/failed`. The running state is committed before capability execution, and the completed state is committed only after the runner returns a typed `CapabilityDataflowExecutionResult` whose `verified` flag is true.

The public record exposes task ID, state, request digest, attempt count and coarse progress. Output and graph evidence appear only for `completed`. Queued, running, interrupted and failed states expose no result. Failure records contain an exception class or structured status but omit exception text, preventing provider names, paths and transport details from crossing the App boundary.

The store uses write-new-file, file `fsync`, atomic replace and directory `fsync`. On restart, any persisted `running` task becomes `interrupted`, its possible result is cleared, and it may be retried. The whole store payload has a canonical SHA-256 envelope, so torn or accidental modification fails closed. This digest is an integrity check, not protection against a local attacker who can rewrite both payload and digest.

The end-to-end probe passes 10/10 checks using the two-stage Capability Dataflow VM: verified completion survives restart, duplicate submission does not duplicate execution, failure details are redacted, a simulated crash cannot publish a partial value, and retry reaches verified completion with a higher attempt count. Ten targeted tests and the full **549/549** regression pass, with one expected conditional skip. Evidence is stored in `reproduction-061/app-session.json`.

This is the first stable interface suitable for a UI process, but it is not yet an application server or desktop App. It has no authenticated IPC, multi-process writer lock, cancellation, streaming progress, user-facing task compiler, or OS keychain-backed integrity key. Those are the next product boundary.
