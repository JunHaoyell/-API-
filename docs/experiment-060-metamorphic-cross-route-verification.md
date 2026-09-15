# Experiment 060 — Metamorphic Cross-Route Verification Without Known Labels

Experiment 059 required a platform route and a signed managed route to agree, but correlated errors could still pass. Experiment 060 adds a second, answer-free constraint: a declared input transformation must produce the expected relation between two independently cross-route-consensed outputs.

## Verified relation flow

The program first runs `cap.invoke.consensus` on a source phrase, checks only that its label belongs to the binary output domain, and commits it as VERIFIED. It then runs a second cross-route consensus on the transformed phrase. The new `equals_ref` and `not_equals_ref` rules compare the second RAW value with the first VERIFIED value using strict canonical JSON equality. A RAW or forward reference is rejected statically; a failed relation leaves the transformed value uncommitted.

No case-specific positive or negative answer appears in the bytecode. Two relation types are exercised: word-order paraphrases must retain the label, while controlled replacement of positive sentiment terms with negative terms must change it. This relation metadata is part of the trusted program and is much weaker than unrestricted natural-language equivalence.

## Target-Mac result

All eight complete input strings are absent by exact match from Experiment 035 training rows and the prior frozen evaluation set. Chrome 152.0.7977.84 passed two offline readiness controls. With the browser context offline, four relation programs passed: two invariance pairs and two polarity-reversal pairs. Each program performed four real invocations: native plus signed managed consensus for the source, then native plus signed managed consensus for the transformation. Every individual consensus contained two witnesses across two route classes.

The empty managed cache caused two verified local HTTP acquisitions, two commits and two local HTTP requests. Four positive relation programs plus one negative control caused ten learned MLP forward passes. External page requests and instrumented external AI API calls were zero.

The live negative control ran an actual invariance pair but deliberately declared `not_equals_ref`. Both routes agreed on both values, yet the relation verifier rejected the second value after four executions. Only the already verified source register remained committed; the transformed RAW value did not commit.

Six targeted tests verify invariant and reversal success, exact-unseen corpus membership, absence of expected labels, relation-failure atomicity, and static rejection of RAW relation references. Full regression passes **539/539**, with one expected conditional skip. Machine-readable evidence is `reproduction-060/metamorphic-sentiment-live.json`.

## Claim boundary

This result catches some correlated errors, including a constant-label failure on a relation that requires change. It still does not prove either label is true. Both routes may satisfy the same relation while being wrong, and the transformation specification itself can be incorrect. The corpus remains eight short English sentiment phrases close to the MLP training vocabulary, on one Mac. A useful App needs a signed library of task-specific transformations and broader tasks such as structured extraction and summarization.
