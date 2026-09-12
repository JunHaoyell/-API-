# Experiment 050 R1 — Live Probe Evidence Correction

## Why this revision exists

The first Experiment 050 live host probe used `playwright.chromium.launch()` against an installed Chromium-family browser. That is not a neutral instrument for Chrome built-in AI capability discovery because Playwright normally launches Chromium with test-oriented switches that can disable background networking and component updates. Chrome built-in AI relies on browser-managed model/component provisioning. Therefore an `unavailable` result from that launch path is not strong evidence that the physical host is incapable.

R1 changes the instrument rather than changing the capability contract.

## Corrections

1. Chrome is launched as a native process with a dedicated persistent user-data directory and a DevTools port.
2. Playwright attaches afterward with CDP; Playwright's browser launch defaults are not used.
3. The dedicated profile is retained under `reproduction-050/chrome-native-profile` so browser-managed provisioning can persist across reruns.
4. Browser diagnostics include version, profile-volume free space, RAM, CPU count, secure-context status, `LanguageModel` presence, WebNN presence, `chrome://version`, `chrome://on-device-internals`, and `chrome://components` snapshots when readable.
5. macOS Apple Foundation Models is always represented in the host record. SDK/compiler/probe failure no longer makes the backend disappear from the summary.
6. Apple diagnostics include `sw_vers`, Xcode selection, Swift compiler version, macOS SDK path/version, compile stderr, and `SystemLanguageModel` unavailability reason when the probe can run.

## Evidence semantics

- `observation_status=probe_failed` means the measurement path failed. It is **not** evidence that the host lacks the capability.
- `observation_status=observed, availability=unavailable` means the API was observed and reported itself unavailable for the requested contract/options.
- Only a successful live semantic challenge creates conformance evidence.
- Browser page request observation is not packet capture of browser/OS background services.

The deterministic portability result and contract digest are intentionally unchanged by this instrumentation revision.

7. The Prompt API probe now selects Google Chrome specifically. Generic Chromium or Microsoft Edge is not silently treated as equivalent evidence for Chrome's built-in `LanguageModel` capability.
