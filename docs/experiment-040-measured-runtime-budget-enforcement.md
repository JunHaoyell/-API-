# Experiment 040 — Measured Runtime Budget Enforcement

## Research question

Experiment 039 authenticates a publisher's minimum resource declaration and checks whether the current device is eligible before execution. That still leaves a different question unresolved:

> Does the implementation actually stay inside an authenticated execution envelope when it runs?

A trusted publisher can sign a `ResourceProfile` saying that a model is suitable for a device and still underestimate or misstate its actual process cost. Experiment 040 therefore adds a second, independent boundary: a signed maximum **Runtime Budget Profile** plus locally observed execution measurements.

This experiment does **not** claim to be an OS sandbox or a hard real-time resource limiter. The prototype measures process-local resource use and denies capability grant after an observed violation. Hard-kill worker isolation, GPU/VRAM quotas and cgroup/job-object style enforcement remain future work.

## Runtime Budget Profile

Each measured implementation can bind a `RuntimeBudgetProfile` containing:

- exact `ImplementationManifest` SHA-256;
- current signed release epoch;
- maximum peak RSS delta;
- maximum wall-clock milliseconds;
- maximum process CPU milliseconds.

The profile is signed by the same publisher namespace that authorizes the implementation. It must match the current anti-rollback release epoch. A profile cannot be modified, rebound to another implementation, signed by a different publisher, or replayed from an older release without being rejected before loader execution.

## Local measurement

`ProcessRuntimeObserver` measures:

- process RSS baseline;
- sampled peak process RSS during the loader call;
- RSS delta from the invocation baseline;
- wall-clock duration;
- process CPU duration.

RSS sampling uses the optional local `psutil` dependency. No remote telemetry service is used. The `psutil` import is lazy so Experiments 021–039 stay importable without the optional Experiment 040 dependency.

The measured output is local evidence. Publisher metadata never supplies the observed numbers.

## Execution authority

The execution path is now:

```text
Device Profile + signed minimum Resource Profile
        ↓
pre-execution admission
        ↓
Signed Runtime Budget Profile
        ↓
verified artifacts / bundle
        ↓
loader executes under local observer
        ↓
actual RSS / wall / CPU measurement
        ↓
within budget? ── no ──> deny capability grant / fallback
        │
       yes
        ↓
output Schema
        ↓
Verifier
        ↓
Verified Capability Result
```

An over-budget loader may already have computed an output. That output is intentionally discarded before Schema/verifier completion and does not become a capability result. If another trusted implementation was already resolved, the Outcome Router may try it.

## Frozen adversarial corpus

The 10-case boundary contains 8 adversarial cases and 2 positive controls. The attacks cover:

1. actual RSS usage exceeds the signed maximum;
2. actual wall time exceeds the signed maximum;
3. actual CPU time exceeds the signed maximum;
4. missing Runtime Budget Profile;
5. Runtime Budget Profile changed while reusing the old signature;
6. profile rebound to another Implementation Manifest;
7. stale profile replay after release epoch advances;
8. budget profile signed by a different publisher namespace.

The two positive controls remain under the signed envelope.

### Boundary result

The Experiment 039-style boundary that only uses signed resource admission, but does not measure execution, incorrectly accepts all eight adversarial conditions:

```text
legacy:   8 / 8 unsafe
```

With Experiment 040 enabled:

```text
hardened: 0 / 8 unsafe
positive controls: 0 / 2 false reject
```

## Real process workloads

The runtime enforcement corpus includes real local workloads, not only scripted measurements. A trusted test loader can deliberately:

- allocate and touch process memory while retaining it through the sampling window;
- sleep to create wall-clock pressure;
- execute a CPU loop based on `process_time()`.

The frozen runtime set contains 9 scenarios:

```text
9 / 9 passed
real process measurement: 4 / 4
actual measured budget violations blocked: 3 / 3
measured primary → trusted fallback: 1 / 1
measurement backend unavailable: loader calls = 0
```

The RSS regression is executed in a fresh child process. This matters because a long-lived Python process can retain allocator arenas from earlier tests, making a later allocation reuse already-resident pages and therefore not produce a fresh RSS delta. A fresh worker gives the measurement a well-defined process baseline and is closer to the worker-isolation architecture needed for production.

## What Experiment 040 proves

Within the tested prototype environment:

- a signed resource declaration alone is not treated as proof of actual use;
- measured RSS, wall time and CPU time can veto a capability result;
- measured violations happen after loader execution but before capability grant;
- trusted fallback still works after an over-budget primary implementation;
- missing/tampered/stale/wrong-publisher budget metadata is rejected before loader execution;
- runtime measurement failure is fail-closed;
- successful reports can expose the selected budget digest and measured local evidence.

## What it does not prove

Experiment 040 is **measurement-based grant enforcement**, not hard process containment.

It does not yet prove:

- immediate termination at the instant a memory ceiling is crossed;
- isolation from unrelated allocations in the same process;
- GPU/VRAM peak measurement or accelerator quotas;
- browser WebGPU/WebNN memory accounting;
- concurrent multi-model aggregate budgets;
- energy/thermal limits;
- cgroup, Windows Job Object, macOS sandbox or separate-worker kill semantics;
- production-grade latency SLO scheduling;
- model quality/performance trade-off ranking.

The natural next step is worker isolation: execute a concrete implementation in a separate process/runtime so a hard budget can terminate the worker without destabilizing the host VM.

## Reproduction

Install the Experiment 040 measurement dependency if necessary:

```bash
python3 -m pip install -r requirements-040.txt
```

Then run:

```bash
python3 -m experiments.reproduce_experiment_040
```

Outputs are written under `reproduction-040/` and the complete unit suite is executed afterwards.
