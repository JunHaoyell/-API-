# Experiment 058 — Live Native / Managed Switching Under One Semantic Contract

Experiment 057 proved that unified `cap.bind` can reach a real signed ONNX implementation. It did not prove a live platform capability and a managed model were interchangeable for the same task: the prior ONNX numeric probe and Chrome text generation had different semantics. Experiment 058 uses a narrower shared capability, `neural.sentiment.classify`, to test that boundary directly.

## Common contract and two real routes

The frozen task is binary sentiment classification of short English phrases. One unified contract commits the native text capability request, `vdnc.sentiment.binary.v1` semantic profile, and the exact managed `CapabilityManifest` for the Experiment 035 learned MLP. For each phrase, the **identical Capability ISA program** runs on both routes: `cap.bind → cap.invoke → cap.verify → ret`. Its request contains only the text; its benchmark verification rule contains the frozen expected label. Provider, model, implementation, browser API and artifact addresses are absent from the bytecode.

The native route is the target Mac's Chrome `LanguageModel`. The adapter creates independent readiness and evaluation sessions. With the browser context offline, the readiness session classifies one positive and one negative control. The trusted adapter checks both individual labels and then constructs native attestation and semantic evidence bound to a fresh nonce. The unified host chooses this eligible native route and invokes the evaluation session through an opaque lease.

The managed route is the Experiment 035 signed tiny sentiment MLP. The host binds the same contract without a native candidate, verifies the publisher chain, release and signed semantic authorization, then acquires the exact model and tokenizer bytes from a local HTTP fixture. The existing `vdnc.mlp-text-classifier/v1` loader performs a learned neural forward pass for each phrase. The two sources are local test HTTP endpoints; this is not a new public-internet acquisition measurement.

## Target-Mac result

Chrome 152.0.7977.84 reported its platform model as `available`. Both offline readiness controls passed. Chrome classified all eight frozen phrases correctly; the signed MLP independently classified the same eight correctly. For **each matched phrase**, native and managed execution had identical program digest, output, execution-graph digest and verification-chain digest. The unified contract digest was `518de7a8cb89ca6e69c04cee1d32c2197f3a5c37e4c5869b959f770cc9a5d270`.

Before the managed route ran, the native route caused zero model artifact acquisitions, zero local model HTTP requests and zero MLP inference calls. On the managed route, the empty cache caused exactly two model/tokenizer HTTP requests, two verified acquisitions and two commits, followed by eight real MLP forward passes. No external page request was observed. Browser-context inference was offline. External AI API calls in the instrumented paths were zero.

Six targeted boundary tests pass: a forged readiness summary cannot admit a native lease; native failure can fall through to signed managed execution; wrong native output produces zero verified register commits; publisher revocation after managed binding blocks inference; the public bytecode is route-blind; and same-input native/managed results produce identical public evidence. The formal reproduction also runs the 29-test related suite. Full project regression passes **518/518**, with one expected conditional skip. Machine-readable target evidence is `reproduction-058/unified-sentiment-live.json`.

## Claim boundary

Experiment 058 freezes **one-host, one-task-family, eight-phrase** live route switching under a common semantic contract. It is empirical agreement on this frozen corpus, not proof of general sentiment-model equivalence or arbitrary text-generation equivalence. The benchmark embeds known labels in `cap.verify`; an application classifying unknown text would need a different acceptance rule or external ground truth. Chrome was already provisioned in a persistent profile; this run does not measure first-time browser model provisioning. Browser-context offline mode and page-request accounting do not constitute packet-level proof about every browser service process. The managed MLP uses the 035 loader path, not the 057 ONNX isolated-worker sandbox. Cross-OS live portability and production-grade semantic certification remain open.
