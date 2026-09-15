# Experiment 059 — Cross-Route Consensus for Exact-Unseen Inputs

Experiment 058 used a strong but benchmark-specific verifier: every Capability ISA program contained the known expected label for that case. That proves route interchangeability on a frozen corpus, but it cannot verify an application request whose answer is not known in advance. Experiment 059 moves that boundary by requiring agreement across distinct execution and trust domains before an unknown case can enter the VM's ordinary verification flow.

## Capability ISA v0.6

`vdnc-cap-isa/0.6` adds `cap.invoke.consensus`. The application supplies an opaque capability lease, a provider-free request, a minimum witness count and a minimum route-class count. For this experiment both thresholds are two. The unified host revalidates every route at invocation, executes one eligible platform-native route and the signed managed implementation, groups outputs by strict canonical JSON equality, and returns a RAW value only when one group satisfies both thresholds.

Two managed implementations still count as one route class. A native-only or managed-only result therefore cannot satisfy the experiment's cross-domain requirement. The host reports only counts and digests to the VM; provider, implementation, model, browser API and opaque-handle identity remain outside public bytecode and execution results. A fresh fence token binds the host response to the current invocation, and the VM recomputes the agreement digest over the exact request, output and declared counts.

Consensus does not bypass semantic verification. Its output remains RAW. Experiment 059 applies a fixed output-domain rule, `one_of ["positive", "negative"]`, before `ret`; it does not place the case-specific expected answer in the program.

## Target-Mac live result

The live corpus contains eight complete phrases absent by exact string match from both Experiment 035 training rows and its prior frozen evaluation set. The words and sentiment patterns are still close to that small model's training distribution, so this is an exact-unseen test rather than a broad out-of-distribution claim.

Chrome 152.0.7977.84 first passed the same positive and negative offline readiness controls used in Experiment 058. While the browser context remained offline, every one of the eight requests executed through Chrome's local `LanguageModel` and the signed Experiment 035 learned MLP. All eight produced two agreeing witnesses across two route classes, passed the output-domain verifier and matched the labels used only for post-hoc benchmark scoring: **8/8**.

The empty managed cache caused exactly two local HTTP model/tokenizer requests, two verified acquisitions and two commits. The eight admitted cases, one disagreement control and one managed-only control caused ten real MLP forward passes. No external page request was observed, and instrumented external AI API calls were zero.

## Live negative controls

The first control executes both real routes and then deliberately corrupts the native adapter's observed label. The two outputs disagree, `cap.invoke.consensus` fails with `unified_consensus_disagreement`, both executions are counted, and the failure evidence contains zero verified-register commits.

The second control binds only the signed managed route. Its real MLP execution succeeds, but the single route class cannot meet the threshold and fails with `unified_consensus_insufficient`.

The 15 targeted tests also reject stale fence tokens, fabricated witness and route-class counts, forged agreement digests, invalid thresholds, direct return of a consensus RAW value, native-only execution, managed-only execution, and two managed implementations presented as cross-class evidence. Related unified-capability tests pass, and the full project regression is **533/533**, with one expected conditional skip.

Machine-readable target evidence is in `reproduction-059/consensus-sentiment-live.json`.

## Claim boundary

Experiment 059 shows that VDNC can withhold an exact-unseen result until two separately authorized execution routes agree and the result satisfies a route-independent output contract. Agreement is evidence against a route-specific fault; it is not ground truth. The two classifiers can share training concepts, benchmarks or systematic biases, so correlated wrong answers can pass. The corpus is eight short English binary-sentiment phrases on one Mac, and several phrases recombine vocabulary seen during MLP training. Browser-context offline mode and page-request accounting are not packet-level isolation. The managed sentiment path still uses the 035 loader rather than the ONNX isolated-worker path.

A stronger next gate should target correlated error directly: add transformations whose expected relation is known without knowing the answer, execute them across multiple route families, and reject violations through metamorphic verification.
