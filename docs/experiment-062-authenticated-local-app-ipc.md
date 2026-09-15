# Experiment 062 — Authenticated Local App IPC and Cooperative Cancellation

Experiment 061 created a durable session API inside one process. Experiment 062 makes that boundary callable by a separate desktop UI process through a local Unix-domain socket.

The daemon owns the session store and acquires a non-blocking filesystem lock before opening the socket, so a second writer for the same application data directory fails before serving requests. The directory is mode 0700; the socket, writer lock and 256-bit random bearer-token file are mode 0600. Requests must come from the same OS user when peer credentials are available and must authenticate with a constant-time token comparison. The versioned, length-bounded JSON-line protocol supports `submit`, `get`, `run` and `cancel` with exact request shapes.

Execution publishes coarse phases from a fixed vocabulary. A concurrent cancellation marks an in-flight task before its next checkpoint; even if a runner returns a VERIFIED result after cancellation was requested, the final pre-commit check converts the task to `cancelled` and discards the result. This is cooperative cancellation and commit fencing, not proof that underlying model computation stopped immediately.

The target-Mac IPC probe passes 6/6 checks: authenticated verified completion, wrong-token rejection, second-writer rejection, owner-only runtime permissions, queued cancellation with no result, and provider-free public results. The 17 targeted session/IPC tests additionally exercise concurrent running cancellation and migration of Experiment 061 stores. Full regression passes **556/556**, with one expected conditional skip. Evidence is `reproduction-062/app-ipc.json`.

This is sufficient for a local desktop UI prototype to submit and monitor verified tasks. It is not yet an installable App: the bearer token is protected by filesystem permissions rather than Keychain, the daemon has no launchd lifecycle, cancellation is cooperative, and there is no signed application bundle, UI or natural-language task compiler wired to the protocol.
