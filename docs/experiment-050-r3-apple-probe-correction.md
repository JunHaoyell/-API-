# Experiment 050 R3 — Apple probe correction

R2 proved macOS live conformance through Chrome, but the Apple baseline still reused the Experiment 049 source and could compile-fail before distinguishing an unavailable SDK/module from an unavailable runtime model.

R3 makes the Apple measurement ladder explicit:

1. A dedicated baseline source is always an `@main` program, including the `canImport(FoundationModels) == false` branch.
2. Runtime references are protected by `#available(macOS 26.0, *)`, so a lower deployment target does not itself erase the observation.
3. `sdk_module_unavailable`, `os_version_unsupported`, model unavailability, structured-API compile failure, and semantic-challenge failure are separate evidence states.
4. The structured challenge remains separate from baseline availability and is the only Swift path that can satisfy `vdnc.text.generate.structured.v1`.

This revision does not weaken the Experiment 050 portability contract or freeze boundary.
