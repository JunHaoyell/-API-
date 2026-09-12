# Experiment 038 — Capability Resolver / Model-Independent Invocation

## Goal

Experiments 036–037 proved that VNC-VM can automatically acquire, verify, cache, tokenize, and execute a real public pretrained Transformer. However, the application still named a concrete implementation such as `neural.transformer.bert-tiny-public-text`. Experiment 038 removes that remaining model binding from the application boundary.

The application now declares only:

```text
capability = neural.transformer.text-probe
capability_manifest = <exact signed/content-bound abstract contract>
input = {"text": "..."}
```

It does **not** declare an implementation id, implementation manifest, model family, tokenizer, source URL, loader id, or fallback implementation list.

## Resolver boundary

`CapabilityResolver` scans installed/discovered implementation manifests and admits a candidate only when all currently checkable execution-authority conditions hold:

1. the candidate's `CapabilityManifest.capability_id` equals the requested abstract capability id;
2. the exact Capability Manifest digest equals the application's expected manifest;
3. the Implementation Manifest is bound to that same manifest digest;
4. the trusted loader exists;
5. publisher chain verification succeeds under the current trust store;
6. signed release freshness / anti-rollback checks succeed;
7. every required artifact is either already verified in the committed cache, repairable from a bound source, or acquirable from a bound source.

Rejected candidates never become execution attempts.

## Ranking policy

Experiment 038 deliberately avoids unsigned quality or performance claims. The first resolver policy uses only verifiable local state:

```text
verified committed cache
    > repairable committed cache
    > acquirable artifact set
```

Candidates in the same state are ordered by total bound artifact size and then stable implementation id. This provides deterministic behavior while leaving device/accelerator/quality-aware ranking for a later experiment where those requirements can be bound into signed metadata.

## Trusted discovery and execution

For a resolver-selected candidate, VNC-VM internally supplies the exact already-registered `ImplementationManifest` to the existing 026–037 execution path. The application never supplies it. This is safe only because resolution preflight first proves that the implementation is authorized for the exact abstract Capability Manifest.

Once selected, the candidate still passes the ordinary execution chain again: publisher/release checks, artifact acquisition and identity, bundle publication, trusted loader, output schema, and verifier. Resolver admission does not bypass those boundaries.

If the first resolved implementation later fails acquisition or another fallback-eligible implementation boundary, runtime routing moves to the next resolved candidate. An input-schema or verifier-policy failure still stops rather than switching implementations to bypass the application's contract.

## Frozen adversarial boundary

The 10-case corpus contains eight adversarial cases and two positive controls. The adversarial cases cover:

- untrusted implementation selection;
- revoked publisher selection;
- signed-release rollback selection;
- same abstract id with the wrong Capability Manifest;
- missing artifact with no bound source;
- downloading a candidate while a valid cached candidate exists;
- stopping after the first acquisition failure instead of trying another authorized implementation;
- forcing the application to name a concrete implementation.

The implementation-centric / naive-discovery baseline violates all 8 adversarial invariants. The trust-aware resolver violates 0/8 and produces 0/2 false rejects.

## Runtime enforcement

Nine runtime cases cover abstract cached execution, cached-over-download ranking, trust filtering, manifest filtering, rollback filtering, acquisition-failure fallback, no-eligible-candidate fail-closed, deterministic equal-rank ordering, and missing-artifact filtering.

Results:

```text
runtime cases:                         9/9
trusted filtering:                     4/4
automatic implementation fallback:     1/1
no-eligible-candidate loader calls:     0
```

The application-side task used by the execution test has:

```text
implementation_manifests = []
fallback_capabilities = []
```

and names only `neural.transformer.text-probe`.

## Real public Transformer integration

`experiments.public_capability_resolution` reuses the real BERT-Tiny + BERT uncased vocabulary path from Experiments 036–037. It additionally registers an untrusted decoy implementation advertising the same abstract capability. The application still names no implementation.

Expected behavior on a normal internet-connected host:

1. resolver rejects the decoy with `publisher_key_untrusted`;
2. resolver selects `neural.transformer.bert-tiny-public-text`;
3. VNC-VM automatically acquires `model.safetensors` and `vocab.txt` if absent;
4. natural-language text is tokenized and passed through the two-layer BERT runtime;
5. warm execution performs no extra HTTP acquisition;
6. a rebuilt registry with no configured source executes from persistent cache.

Run this optional public leg with:

```bash
python3 -m experiments.reproduce_experiment_038 --public
```

The default reproduction is fully deterministic and offline; `--public` adds the real public-model leg.

## Result

Core Experiment 038 result:

```text
legacy/naive resolver:   8/8 unsafe
trust-aware resolver:    0/8 unsafe
positive false rejects:  0/2
runtime:                 9/9
unit tests:              284/284
external AI API calls:   0
```

## What this proves

Experiment 038 establishes the first model-independent invocation boundary in the prototype:

> The application targets an abstract, content-bound neural capability; VNC-VM discovers, filters, ranks, and executes an authorized concrete implementation without the application naming a model.

This is the first experimental step that directly realizes the design rule:

> **Developers target capabilities, not models.**

## Limits

Experiment 038 does not yet prove optimal device-aware scheduling. The first ranking policy uses cache state, artifact availability, bound size, and deterministic id only. It does not yet model RAM/VRAM limits, WebGPU/WebNN/NPU availability, latency, energy, benchmark quality, license restrictions, or privacy policy. Those claims must be signed/bound before they can safely influence resolver authority.

The optional public path currently has one trusted real Transformer implementation plus an intentionally untrusted decoy; it does not yet demonstrate two genuinely different pretrained model families implementing the same capability.
