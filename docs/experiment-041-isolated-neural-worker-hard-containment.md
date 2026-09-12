# Experiment 041 — Isolated Neural Worker / Supervised Hard Containment

## Research question

Experiment 040 can measure a loader in the host Python process and deny the resulting capability grant after an RSS/wall/CPU budget violation. It cannot stop a runaway loader before the workload completes, and a hard process exit or ordinary uncaught loader exception can terminate/corrupt the host runtime. Experiment 041 asks whether manifest-bound neural loaders can instead run in a fresh child process whose failure is contained and whose signed runtime budget is actively enforced by the parent supervisor.

## Boundary introduced

For implementations/capabilities that require isolation, the verified artifact snapshots are materialized into a private temporary worker directory. A fresh Python subprocess reconstructs each `ArtifactDescriptor`, re-verifies the exact bytes, builds the trusted built-in loader registry, and announces `ready`. The child then blocks on a start gate. Only after the parent samples child RSS and CPU baselines does it release that gate.

During execution the parent samples the worker with `psutil` and enforces the already-signed `RuntimeBudgetProfile`:

- `max_peak_rss_delta_bytes`: child RSS delta above its post-startup baseline;
- `max_wall_millis`: wall time after the start gate;
- `max_cpu_millis`: child CPU-time delta after the start gate.

A breach causes `proc.kill()` and a fail-closed outcome. Unexpected child exit and ordinary loader exceptions become `isolated_worker_crashed`. Only a successful JSON result from a zero-exit worker may continue into output Schema and verifier processing. Child output is never unpickled by the host.

The worker does **not** receive execution authority merely because it starts. Publisher identity, release freshness, Resource Profile, Runtime Budget Profile, artifact identity, acquisition, bundle publication and loader availability are still checked in the host before worker launch.

## Frozen adversarial corpus

The 8 adversarial cases are:

1. real 64 MiB allocation against an 8 MiB RSS-delta budget;
2. sleep beyond the signed wall-time budget;
3. busy-loop beyond the signed CPU-time budget;
4. loader `os._exit(77)`;
5. ordinary uncaught Python loader exception;
6. loader attempts to mutate process environment state;
7. memory-overrun primary implementation followed by a safe candidate;
8. crashing primary implementation followed by a safe candidate.

Two positive controls cover a normal explicit execution and normal abstract-capability selection.

The legacy boundary is not a synthetic boolean comparator. Each dangerous case is run in a fresh process with Experiment-040-style in-process/post-hoc measurement and isolation disabled. As a result, hard exits really kill that legacy host process, environment mutation really changes its host state, and memory/wall/CPU workloads complete in-process before post-hoc rejection.

## Results

Frozen boundary:

- legacy same-process/post-hoc boundary: 8/8 adversarial containment invariants violated;
- fresh subprocess + parent supervision: 0/8 violated;
- positive-control false rejects: 0/2.

Runtime enforcement:

- 10/10 scenarios passed;
- memory / wall / CPU hard-limit cases: 3/3;
- hard exit / Python exception containment: 2/2;
- isolated primary failure -> trusted fallback: 2/2;
- child state mutation did not reach host: 1/1;
- after a killed/crashed worker, the same host VM successfully ran a subsequent safe implementation: 1/1.

A separate unit test executes the Experiment-035 learned MLP loader in a fresh worker process and receives a genuine neural classification result, proving this supervisor is not limited to the synthetic containment probe loader.

Full regression: 316/316 tests pass.

## What the experiment proves

041 establishes a **process-failure containment boundary** for trusted neural loaders:

- model/loader hard exit does not terminate the host VM;
- ordinary loader exception does not unwind through the host VM;
- child memory state and environment mutations do not modify the host process;
- signed RSS/wall/CPU limits can cause the child to be actively terminated rather than merely causing a post-hoc grant denial;
- a failed worker can be routed to a different already-authorized implementation;
- a real neural loader can execute behind the same fresh-process boundary.

## What it does not prove

The parent supervisor is stronger than Experiment 040 measurement, but it is not yet a full operating-system sandbox or formal hard quota:

- RSS/CPU are sampled; a worker can transiently exceed a threshold between samples before the parent kills it;
- no cgroup, macOS sandbox profile, Linux namespace/seccomp, Windows Job Object, AppContainer or RLIMIT proof is claimed;
- the worker currently inherits the host user's filesystem/network privileges and environment (mutations do not flow back, but side effects on external resources are not sandboxed);
- GPU/VRAM/WebGPU/NPU memory is not contained;
- built-in trusted loader discovery is used in the fresh worker; arbitrary dynamically registered Python callables are intentionally not serialized into it;
- snapshot materialization duplicates bytes into a private temporary workspace and is not yet a zero-copy/mmap model handoff suitable for multi-GB models;
- Windows-specific process-kill/accounting semantics have not been validated in this experiment.

These limits motivate the next phase: platform-specific sandbox/OS quota enforcement and efficient read-only artifact handoff, rather than returning to same-process execution.
