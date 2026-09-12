# Experiment 051 — Capability ISA / Provider-Blind Neural Bytecode

## Hypothesis
A VDNC application can compile a neural task into a canonical, provider-blind instruction stream whose semantics survive model, runtime, provider, and OS replacement. Provider identity belongs to the VM's injected lease/executor state, never to application bytecode.

## ISA v0.1
The initial instruction set is deliberately small:

- `cap.bind` — bind a named semantic slot to an externally injected `PortableCapabilityLease`.
- `cap.invoke` — invoke the bound capability with an opaque user payload.
- `cap.verify` — verify the returned value against deterministic acceptance rules.
- `ret` — return only a previously verified register.

A program cannot contain an opaque lease handle, provider/model/backend/runtime/API-surface field, endpoint, URL, or vendor opcode. User payload remains opaque so ordinary user text may legitimately mention words such as Apple or Chrome without creating provider lock-in.

## Security / correctness invariants
1. Static verification occurs before the first capability invocation.
2. Lease capability ID, contract digest, and semantic profile must match the slot exactly.
3. Unknown/vendor/network opcodes are rejected.
4. Capability outputs are untrusted until `cap.verify` succeeds.
5. `ret` may reference only a verified register.
6. Public execution results expose no provider/model/backend identity.
7. Internal provider replacement changes only host state, not program digest.

## Claim boundary
The deterministic suite demonstrates provider-blind bytecode semantics and verified-return behavior with injected leases. It does not, by itself, prove a native Apple/Chrome/Windows model executed the bytecode. A target-host executor probe is the next empirical gate.

## Live Chrome executor gate
`python3 -m experiments.reproduce_experiment_051 --live` launches Google Chrome natively, attaches over CDP, prepares the platform-managed local language model, takes the page context offline, then executes the exact canonical ISA program through an opaque lease. The Chrome-specific `LanguageModel` API exists only inside the host executor adapter; bytecode and public execution results remain provider-blind.
