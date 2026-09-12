# Experiment 049 browser native-capability probe

This harness does **not** load an application-owned model. It probes platform-managed browser capabilities:

- Chrome `LanguageModel.availability()` and `LanguageModel.create()` for built-in local text generation;
- `navigator.ml` / WebNN as a low-level hardware-abstracted neural graph runtime;
- an offline structured-output challenge after the Chrome session is prepared.

The probe deliberately keeps WebNN and a language-model capability distinct. Presence of `navigator.ml` does not imply that a ready-to-use text model exists.
