# Experiment 050 R2 — Provisioning State + Apple SDK-Ladder Probe

## Trigger

R1 on the target Mac produced two distinct observations:

- Chrome `LanguageModel` was observed with `availability=downloadable`.
- Apple Foundation Models was not observed because the single all-features Swift probe failed to compile.

These are not equivalent failures. R2 makes the evidence states explicit.

## Chrome correction

`downloadable` is now represented as `provisionable_pending_user_activation`, not as capability absence. The host is still non-conformant until platform-managed provisioning is explicitly allowed and a live offline structured-output challenge passes.

When `--allow-platform-download` is provided, the native Chrome profile is reused, a real click supplies user activation, `LanguageModel.create()` is allowed to trigger Chrome-managed provisioning, post-create availability is re-read, and the structured-output challenge is run with the browser context offline.

The VM does not fetch a model artifact itself and does not name the model in the application contract.

## Apple correction

The Apple probe is split into two compile/run stages:

1. **Baseline availability probe** — references only `FoundationModels`, `SystemLanguageModel.default`, `availability`, and `isAvailable`.
2. **Structured semantic probe** — compiled separately and uses `@Generable` plus a generated object whose integer value must equal 7.

This prevents a newer SDK-only inspection symbol from making the baseline Apple capability disappear. A successful baseline observation is not enough for `vdnc.text.generate.structured.v1`; only the structured challenge can satisfy that semantic profile.

## Evidence states

- `probe_failed`: measurement/toolchain failure; not capability absence.
- `observed + unavailable`: platform API explicitly reports not ready/eligible.
- `downloadable`: platform capability is provisionable but not yet ready.
- `available + challenge failed`: runtime exists but semantic contract is not verified.
- `ready_verified`: live structured challenge passed under the required locality policy.

## Claim boundary

R2 still does not freeze Experiment 050. Cross-platform empirical proof requires at least two distinct OS families with the same capability contract digest and semantic profile and passing live challenges.
