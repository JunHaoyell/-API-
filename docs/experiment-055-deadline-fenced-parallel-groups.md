# Experiment 055 — Deadline-Fenced Parallel Groups

Experiment 054 proved atomic commit after a parallel group settles, but an unbounded branch could still hold the VM indefinitely. Experiment 055 asks: **can a deadline seal the execution epoch so a late result cannot re-enter VM state or trigger downstream work?**

## ISA v0.5

`vdnc-cap-isa/0.5` adds `cap.parallel.deadline`. It retains the v0.4 branch structure and adds an integer `deadline_ms` from 1 through 600,000. All earlier rules remain: two to eight branches, unique names and destinations, leases bound before use, and requests/rules limited to the pre-group VERIFIED snapshot.

The explicit opcode prevents an older VM from silently interpreting deadline bytecode as an unbounded parallel group. v0.2-v0.4 programs remain accepted by the new verifier.

## Deadline and fencing semantics

The reference runtime submits all declared branches and waits only until the signed program deadline. If the group has not fully settled, the VM records unfinished branches as `deadline_exceeded`, atomically commits no branch destinations, seals structured failure evidence and returns. A sibling that completed before the deadline is also withheld because group commit is all-or-nothing.

Generic thread executors cannot forcibly kill a running Python function. Their late futures may finish in the host, but they have no callback into the sealed register maps. Tests snapshot the failure object, observe the delayed host completion later, and confirm that evidence and downstream invocation count remain unchanged.

A deadline-aware platform adapter receives a fresh random fence token. Its outcome is accepted only if the token matches the current call and its output/error/timeout names form a consistent subset of declared branches. Stale tokens, unknown names, and a branch reported as both output and timed out fail closed. The token is execution-local and is excluded from public deterministic evidence.

## Deterministic results

The frozen boundary contains eight adversarial programs and two positive controls. An unbounded/stale-result baseline fails 8/8 adversarial cases. The v0.5 verifier fails 0/8 with 0/2 false rejects. Enforcement passes 22/22.

The slow-branch control uses a 20ms deadline and a 150ms host branch. The VM returns before the branch completes, commits zero verified branch registers and performs zero consumer calls. After the late host event arrives, the sealed failure evidence remains byte-for-byte unchanged. Repeated timeout runs produce the same provider-blind evidence.

Canonical 100ms program digest:

`018151fc5cf1c4333d25301648a066ff92f355a70e8ec1b32f8d09e74808556b`

## Target-browser result

The target Apple Silicon Mac ran Chrome 152.0.7977.84. The positive control used a 120,000ms deadline and program digest `da4b139ea52390d2bc16dbf65abe5831ecec8d7e5be10f7bc28f82dbfc3b8859`. After the offline structured readiness challenge, two independent branch sessions were in flight together, both verified, and the consumer returned `{"result":7}`. All calls ran while the browser context was offline; no external page request or external AI API call was observed.

The same browser sessions then ran an independent forced-timeout control with a 1ms deadline. Both real platform prompts rejected through their `AbortSignal` path after 5.59ms. The VM reported `runtime_parallel_deadline_exceeded:left,right`, recorded two branch invocations, committed zero verified registers and invoked the consumer zero times.

Live main-path evidence:

- execution graph digest `71d56e647f13bf6db3466f2885b630fbce64cfec6ddaa02293847aa8772f4f12`;
- verification chain digest `cc68f9e99c06be3cb86fa87a0f503a11c0729c112c55f0aeaba56a10c9fb4396`.

Forced-timeout evidence:

- program digest `6b39e2839f5b2a8b399eecbeca945a66e86903940eacfa87d326eace4126d6f3`;
- partial graph digest `74dddaf871c8920fc2a8cd773e12184d8e347ebf5572d707fa54c5ee2e5275b2`;
- verification chain digest `121f41a618e06736e5a6e6ef437bc98e1bb35743dd59f5ce1d34fd00b85f6b8e`.

The full project regression passes 489/489 with one expected conditional skip because ONNX Runtime is installed. Exact evidence is stored under `reproduction-055/`.

## Claim boundary

Experiment 055 is frozen for deadline-bounded VM waiting, atomic zero-commit on timeout, stale-adapter fencing, deterministic late-result isolation, and one target-browser AbortSignal timeout observation. A rejected browser prompt promise does not prove that every underlying service or hardware computation stopped immediately. This experiment does not establish process-level hard kill, refund of consumed compute, packet-level isolation or cross-OS behavior.
