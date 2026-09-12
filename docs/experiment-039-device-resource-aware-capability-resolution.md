# Experiment 039 — Device / Resource-Aware Capability Resolution

## Goal

Experiment 038 removed concrete model names from the application boundary, but its resolver still answered only:

> Which implementations are trusted and available?

It did not answer:

> Which of those trusted implementations can this device actually run?

Experiment 039 adds an authenticated resource-admission boundary without changing the application contract. The application still asks only for the abstract capability:

```text
neural.transformer.text-probe
```

The resolver now combines two distinct authorities:

1. **Publisher-authorized minimum requirements** for one exact implementation (`ResourceProfile`).
2. **Locally observed device resources** (`DeviceProfile`).

A candidate becomes eligible only if both the existing 038 trust checks and the 039 resource checks pass.

## Signed Resource Profile

A `ResourceProfile` contains only minimum compatibility requirements:

```text
implementation_manifest_sha256
release_epoch
min_ram_bytes
min_free_disk_bytes
min_cpu_threads
required_accelerators
supported_architectures
```

The profile is bound to the exact `ImplementationManifest` digest **and the current signed release epoch** and is separately signed with the existing Ed25519 publisher mechanism using object type:

```text
resource_profile
```

The signature must belong to the same publisher namespace that authorized the implementation manifest. Therefore an unsigned or cross-publisher resource claim cannot influence resolver authority.

This separation is intentional. `ImplementationManifest` remains the concrete artifact/loader identity established by Experiment 026. Resource requirements cannot be moved to another implementation because the implementation digest is inside the signed profile, and they cannot be replayed from an older release because `ResourceProfile.release_epoch` must equal the current anti-rollback-protected `SignedReleaseEnvelope.release_epoch`. Changing resource requirements therefore requires a new signed release epoch.

## Device Profile

`DeviceProfile` records local facts:

```text
ram_bytes
free_disk_bytes
cpu_threads
architecture
accelerators
```

The default local detector uses only local host information. CPU is always present. When a local PyTorch build is available, CUDA and Apple MPS are added only when PyTorch reports them available. Architecture aliases such as `aarch64 → arm64` and `amd64 → x86_64` are normalized.

For deterministic experiments, callers can inject a fixed device profile. Production-style callers may leave the default provider enabled; the registry re-probes before each resource status check so mutable facts such as available disk can change between resolution and execution.

## Admission order

Experiment 039 extends the 038 resolver pipeline:

```text
abstract capability request
        ↓
exact Capability Manifest
        ↓
Implementation Manifest binding
        ↓
publisher / revocation
        ↓
release freshness
        ↓
loader availability
        ↓
signed Resource Profile
        ↓
local Device Profile compatibility
        ↓
artifact cache/acquisition state
        ↓
ranking
```

Resource incompatibility produces typed rejection statuses:

```text
device_ram_insufficient
device_disk_insufficient
device_cpu_insufficient
device_architecture_unsupported
device_accelerator_unavailable
resource_profile_missing
resource_profile_binding_mismatch
resource_profile_publisher_mismatch
```

Signature failures retain the existing publisher signature statuses.

## Ranking policy

Experiment 038's first-order cache policy remains intact:

```text
cached_verified
  > cached_repairable
  > acquirable
```

Only compatible candidates reach this ranking stage. Within the same cache state, Experiment 039 prefers the lower authenticated minimum resource footprint:

```text
min RAM
→ min free disk
→ min CPU threads
→ number of required accelerators
→ artifact bytes
→ stable implementation id
```

This is a conservative compatibility heuristic, not a performance optimizer. It does not claim that a lower-minimum implementation is faster or higher quality.

## Runtime recheck

Resolver admission does not grant permanent resource authority. An implementation selected while resources are sufficient can become invalid before execution, for example if another process consumes free disk or a device provider reports changed availability.

Therefore the concrete execution path re-verifies the signed Resource Profile immediately before artifact acquisition / bundle loading. The experiment includes a TOCTOU case in which the resolver sees 8 GiB RAM, then the device provider changes to 2 GiB before execution of a 4 GiB implementation. The loader is never called.

## Frozen adversarial boundary

The 10-case frozen corpus contains eight adversarial cases and two positive controls.

Adversarial cases cover:

- cached implementation exceeding available RAM;
- GPU-required implementation on CPU-only device;
- unsupported CPU architecture;
- insufficient CPU threads;
- insufficient free disk;
- missing Resource Profile when the capability requires resource declarations;
- modifying a signed Resource Profile to understate RAM while reusing the old signature;
- rebinding a Resource Profile to a different Implementation Manifest;
- replaying an older correctly signed Resource Profile after the implementation release epoch has advanced.

The Experiment 038 resource-unaware boundary violates all 9 adversarial invariants. The signed profile + device-aware boundary violates 0/9 and produces 0/2 false rejects.

## Runtime enforcement

Eleven runtime cases cover the five core resource fallback dimensions, profile absence/tamper/rollback, lower-resource ordering, execution-time resource recheck, and no-eligible-candidate fail-closed.

Result:

```text
runtime cases:                         11/11
resource filtering:                     8/8
automatic resource downgrade:           5/5
lower-resource equal-state ranking:      1/1
pre-loader non-execution loader calls:     0
```

## Local host probe

The reproduction also runs a non-fixed local device probe. It creates:

- one implementation whose signed requirements fit the observed host;
- one implementation requiring one byte more RAM than the host reports.

The local resolver must select the fitting candidate and reject the oversized one with `device_ram_insufficient`. Exact RAM/disk/thread numbers are host-specific and are not used as frozen benchmark constants.

## Result

```text
resource-unaware resolver:  9/9 unsafe
resource-aware resolver:    0/9 unsafe
positive false rejects:      0/2
runtime:                    11/11
automatic downgrade:         5/5
resource filtering:          8/8
unit tests:                295/295
external AI API calls:          0
```

Experiment 038 regression remains:

```text
8/8 → 0/8
runtime 9/9
trusted filtering 4/4
automatic implementation fallback 1/1
```

The real neural/Transformer unit path from Experiments 035–037 also remains unchanged.

## What this proves

Experiment 039 establishes the first device-aware implementation admission boundary in the prototype:

> VNC-VM can exclude trusted but locally incompatible neural implementations using publisher-signed, implementation-bound minimum resource requirements and locally observed device facts, while preserving model-independent application invocation.

This means an application can continue targeting the same abstract capability while a low-resource host and a high-resource host receive different eligible implementation sets.

## Important limits

The Resource Profile is an **authenticated publisher assertion**, not a measured proof of actual peak resource consumption. A trusted publisher can still understate a model's real RAM/VRAM usage. Experiment 039 proves that the runtime enforces the authenticated declaration correctly; it does not prove the declaration is truthful.

The current detector also does not yet provide:

- free/total VRAM accounting;
- WebGPU/WebNN/NPU capability discovery;
- memory reservation or concurrent resource accounting;
- measured latency/energy/throughput;
- quality-aware scheduling;
- OS/browser quota semantics;
- preemption when resources disappear during a neural kernel;
- attested or benchmark-derived resource requirements.

Those require a later measured-resource / runtime-budget experiment rather than extending trust to self-reported metadata.

## Reproduction

```bash
python3 -m experiments.reproduce_experiment_039
```

The command writes results under `reproduction-039/` and runs the complete unit test suite.
