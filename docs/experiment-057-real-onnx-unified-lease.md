# Experiment 057 — Real ONNX Runtime Through the Unified Capability Lease

Experiment 056 joined the platform lease and signed managed implementation paths using deterministic fixtures. Experiment 057 replaces its managed JSON-output fixture with the real Experiment 047 ONNX Runtime model and execution boundary. The application still runs a single provider/model/backend-free Capability ISA program containing `cap.bind`, `cap.invoke`, `cap.verify` and `ret`.

## Execution path

The unified contract binds `neural.transformer.probe`, its native-request digest, semantic profile and the exact managed Capability Manifest. The host has no native candidate in this experiment, so `cap.bind` selects the signed ONNX implementation. The fixture's publisher-signed semantic authorization is bound to the ONNX Implementation Manifest and the frozen 047 numeric-equivalence checks. The VM passes the token IDs as the managed loader's input and verifies the returned scalar against the expected canonical digest with an exact `equals` rule.

An empty persistent cache causes one source open, one verified acquisition and one artifact commit. `CapabilityRegistry.execute` then rechecks publisher/release/resource/runtime authority and runs the real ONNX Runtime `CPUExecutionProvider` in the macOS `darwin-seatbelt-experimental` isolated worker. A new VM instance is built over the same persistent cache with **no artifact source**. It executes the unchanged bytecode in a fresh sandboxed worker with zero acquisition and zero source opens.

The source in this experiment is a local deterministic byte stream. This run proves the unified lease reaches the verified acquisition and sandbox path; it is not a new public-internet download test. Experiment 035 separately demonstrated cold HTTP acquisition.

## Target-Mac evidence

- Program digest: `9926d0ea9a033f2e1262d56be758f78177e59a86f5680eecb55ed77b7ac9ddc2`.
- Cold and source-free warm output: `sha256:a62fb5cd892c5bfdab155a7cac5752ee3c768faf8db2b140fa65e33a178b81c5`.
- Cold and warm execution graph digest: `5967a16e7fa40052c113764464b069c02ce948f7c5a25f946407e9870e8c66fb`.
- Cold acquisition/source open/commit: `1/1/1`; warm acquisition/source open: `0/0`.
- Both workers report `ONNX Runtime/CPUExecutionProvider`, one native inference call, `darwin-seatbelt-experimental`, and zero worker artifact rehash bytes via the authenticated-cache path.
- External AI API calls: `0`.

Six targeted tests pass. They also verify that a missing source, revoked publisher or corrupt source cannot reach the worker; provider metadata is rejected statically; and an incorrect output digest causes zero verified register commits. Full project regression passes 512/512 with one expected conditional skip. Exact machine-readable evidence is in `reproduction-057/unified-onnx-live.json`.

## Claim boundary

Experiment 057 freezes a real signed ONNX managed implementation reached through the unified lease, including cold acquisition, native inference under the target Mac's experimental Seatbelt backend, and source-free warm restart. It does **not** yet demonstrate one live program switching between an actual platform language-model adapter and an ONNX implementation with the same semantics. The native and managed routes must share an independently exercised semantic contract before that stronger portability claim is valid. The publisher-signed semantic evidence here records the fixture's 047 checks; a bind-time independent challenge across both routes remains future work.
