# Experiment 056 — Unified Native / Signed-Managed Capability Binding

Experiments 035–047 established signed acquisition, exact artifact identity, runtime budgets, isolated workers, OS sandboxing and independent native engines. Experiments 049–055 established provider-blind native leases and verification-gated Capability ISA execution. Before Experiment 056 these were separate paths: `cap.bind` required an externally injected lease, while the secure artifact resolver was available only through the older task runtime.

Experiment 056 asks whether one unchanged Capability ISA program can bind and execute either a verified platform capability or a signed, acquirable managed implementation without naming a provider, model, backend or implementation.

## Unified contract

`UnifiedCapabilityContract` commits four provider-free facts:

- the abstract capability identifier;
- the semantic profile identifier;
- the exact portable native-contract digest;
- the exact managed `CapabilityManifest` digest.

The resulting digest is placed in the program's capability slot. A host configuration cannot substitute another native contract or managed manifest without changing that digest and causing `cap.bind` to fail.

A managed implementation also requires `ManagedSemanticEvidence`. The evidence records an executed and passed semantic challenge, its checks, the semantic profile, the exact capability-manifest digest and the exact implementation-manifest digest. Its publisher signs the evidence with Ed25519. Missing, failed, wrongly bound, untrusted, altered or revoked semantic evidence is rejected before artifact download.

## Host-owned binding and execution

`CapabilityDataflowVM` now accepts an optional trusted `DataflowLeaseResolver`. At `cap.bind`, an explicitly supplied lease remains supported for v0.2–v0.5 compatibility; otherwise the VM asks the resolver to satisfy the provider-blind slot and then applies the existing exact capability/contract/profile lease checks.

`UnifiedCapabilityHost` implements both resolution and invocation:

1. It verifies fresh native attestation and semantic evidence for the current host and nonce.
2. It independently runs the signed managed resolver, including publisher trust, release freshness, loader availability, cache/acquisition state, resource policy and runtime budget preflight.
3. It filters managed candidates through publisher-signed semantic evidence.
4. It prefers an eligible local native route. A native invocation failure may fall through to the already verified managed candidate list.
5. Managed invocation enters `CapabilityRegistry.execute`, which rechecks publisher, release, artifact, resource, runtime and sandbox boundaries and downloads missing exact bytes through the verified acquisition path.

The opaque lease retains no provider, model, backend, adapter or implementation field. Internal route state is keyed by its opaque handle and never enters bytecode, execution-graph evidence or the public result.

Native attestation and managed publisher/semantic authority are rechecked at invocation. The host also freezes the exact implementation manifests selected at bind time; replacing a registry entry after binding causes an implementation-manifest mismatch rather than silently changing the meaning of an existing lease.

## Results

The frozen boundary compares application-owned/provider-specific route binding with the verified unified host. The legacy baseline violates all 8 adversarial cases. The hardened path violates 0/8 and falsely rejects 0/2 positive controls.

Enforcement passes 26/26. It covers automatic native binding, cold signed acquisition, native-to-managed fallback, invalid native evidence, untrusted publisher filtering, corrupt-source fallback, semantic-evidence enforcement, zero execution when no route exists, provider metadata rejection, forged lease rejection, post-bind manifest substitution, publisher revocation and backward compatibility with explicitly supplied leases.

The exact same program executes both routes:

- program digest: `55d615e35f72b722c62cfd631b97dc0a15919811f6e3001a756937bf72774353`;
- execution graph digest: `4f60144fbb790c9bde6f869766f63a8f598f9780467eb01b659296b60134be6c`;
- verification chain digest: `5f29280e7f536ec681f4dc86963bbe84f451ec3ea4b975817fe082fa40d15044`;
- verified output: `{"value": 7}`;
- external AI API calls: `0`.

The related 53-test suite passes, and the full project regression passes 506/506 with one expected conditional skip. Reproduction evidence is stored under `reproduction-056/`.

## Claim boundary

Experiment 056 freezes the architectural bridge between host-resolved native leases and signed/acquirable managed artifacts, including semantic authorization and bind-to-invoke revalidation. Its managed fixture is a deterministic signed executable artifact, not a large neural model, and the native fixture is attestation-driven rather than a new live browser run. It therefore does not yet prove real target-host switching between Chrome/Apple native inference and the ONNX sandbox path under one `cap.bind`.

The next live gate should run the same bytecode twice on the target Mac: first through an available native language-model adapter, then with that route made unavailable through an exact signed ONNX implementation using the existing acquisition, cache, isolated-worker and sandbox chain.
