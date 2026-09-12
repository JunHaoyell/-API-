# Experiment 054 — Atomic Parallel Neural Branch Groups

Experiment 053 introduced verified fan-in but deliberately executed its two producer branches sequentially. Experiment 054 tests the next scheduling boundary: **can independent neural branches overlap without allowing race order or partial success to change the VM's committed state and public evidence?**

## ISA v0.4

`vdnc-cap-isa/0.4` adds `cap.parallel`. A parallel instruction contains between two and eight named branches. Each branch declares its lease, request, RAW destination, verification rules and VERIFIED destination. Requests and relational rules may reference only values verified before the group begins; a branch cannot consume a sibling's in-flight or RAW output.

The static verifier rejects old-version use, singleton or oversized groups, duplicate names, overlapping RAW/VERIFIED destinations, invalid leases, sibling dependencies, provider metadata, malformed references and RAW returns. v0.2 and v0.3 programs remain supported.

## Atomic execution rule

The runtime resolves every request against one immutable pre-group VERIFIED snapshot, starts every branch, waits for the started group to settle, and verifies each output. It then follows one of two outcomes:

1. If every branch passes, all RAW and VERIFIED destinations commit together in declaration order.
2. If any invocation or verification fails, no branch destination commits and no downstream join or consumer executes.

The execution graph serializes branch evidence in declaration order. Wall-clock completion order is excluded, so scheduling races do not alter the public graph or verification-chain digest. This is atomic publication of VM register state; it cannot undo model work that already ran.

The generic reference adapter uses a bounded thread pool. Platform adapters may implement `invoke_many` to dispatch a group using their native concurrency mechanism.

## Deterministic results

The frozen boundary has eight adversarial programs and two positive controls. A partial-publication/register-readiness baseline fails 8/8 adversarial cases. The v0.4 verifier fails 0/8 and has 0/2 false rejects. Enforcement passes 23/23.

Tests force the left and right branches to finish in opposite orders. Successful public results remain byte-for-byte equal, including execution-graph and verification-chain digests. Failure evidence is also equal across opposite completion orders. A malformed branch and an invocation exception both leave the group's VERIFIED register set empty and keep consumer invocation count at zero.

Canonical v0.4 program digest:

`5bbc5a87dc44dbd458699e76509b74f443e7e9a762506d954b342a3c36b9a2f8`

## Target-browser result

The Apple Silicon target ran Chrome 152.0.7977.84. A disposable model session passed the structured readiness challenge while the browser context was offline. The host then injected three independently created capability sessions. The v0.4 program dispatched left and right prompts through one `Promise.all` batch; browser instrumentation observed two simultaneous in-flight invocations. Only after both returned and passed verification did the VM commit them, join their values and invoke the consumer.

The live outputs were `{"value":3}`, `{"value":4}` and `{"result":7}`. All three capability invocations ran while the browser context was offline. The page observed no external request, the public result contained no provider identity, and no external AI API was called.

Live evidence records:

- execution graph digest `1421256c2766ce0db2b23dd0b17900589aa0f59ce6766f8c9d7b020514fef546`;
- verification chain digest `cc68f9e99c06be3cb86fa87a0f503a11c0729c112c55f0aeaba56a10c9fb4396`;
- `maxConcurrentInvokes: 2` and three total capability invocations.

The full project regression passes 477/477 with one expected conditional skip because ONNX Runtime is installed. Reproduction evidence is under `reproduction-054/`.

## Claim boundary

Experiment 054 is frozen for atomic commit of verified parallel branch groups, completion-order-independent evidence, and one target-host browser run with two overlapping in-flight local model prompts. It does not prove that the underlying browser/model service used simultaneous hardware execution. It also does not establish hard cancellation, rollback of completed model work, packet-level isolation, dynamic DAG scheduling or cross-OS behavior.
