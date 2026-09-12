# Experiment 042 — Read-Only Zero-Copy Artifact Handoff + Worker I/O Confinement

## Research question

Experiment 041 moved trusted neural loaders into fresh subprocess workers and allowed the host to kill workers on RSS/wall/CPU violations. Two deployment gaps remained: every verified artifact was copied into a per-worker temporary directory, which is unacceptable for multi-GB models, and the worker still inherited the user's ordinary filesystem/network/subprocess capabilities. Experiment 042 asks whether a persistent verified artifact can be handed to a worker without duplicating its bytes and whether a default-deny worker I/O policy can block common Python-level external side effects without weakening the existing execution-authority chain.

## File-backed handoff boundary

`PersistentArtifactStore.file_snapshot()` verifies a committed artifact by streaming its size and SHA-256 instead of loading the entire file into a Python `bytes` object. It returns an `ArtifactFileSnapshot` containing the exact descriptor plus resolved path, device id, inode and size. For capabilities that explicitly require a confined worker, the VM refuses non-persistent/in-memory stores and uses these file snapshots after acquisition/bundle verification.

The worker protocol then sends only descriptor + file identity metadata. No artifact file is copied into the worker control directory. The child independently opens the committed path, checks device/inode/size, re-hashes the file against the same Artifact Descriptor and only then exposes the file-backed snapshot to the trusted loader. A parent-side path replacement between verification and worker startup is therefore rejected before loader execution.

The reference `vdnc.mmap-io-probe/v1` loader opens the verified artifact read-only and hashes a read-only `mmap`, demonstrating that the worker can consume the persistent cache file without a second full artifact copy.

## Python audit I/O policy

After worker setup, descriptor re-verification and the start gate, the child installs a Python audit-hook policy. The policy permits:

- read-only access to the exact verified artifact paths;
- read-only access to Python interpreter / installed-library roots required by trusted runtime code;
- read/write access to the worker's private control/scratch directory.

It denies at the Python audit boundary:

- arbitrary file reads outside the allowed roots;
- arbitrary writes, deletes, mkdir/chmod/truncate/link/symlink operations outside private worker state;
- attempts to mutate the committed artifact;
- socket creation/use;
- `subprocess.Popen`, `posix_spawn` and `os.system`.

A denial becomes `isolated_worker_io_denied`, which is fail-closed and can participate in the existing implementation fallback routing. The worker result protocol remains JSON-only.

## Frozen adversarial corpus

The 8 adversarial cases are:

1. Experiment-041-style artifact materialization duplicates the artifact into worker temp;
2. arbitrary host-file read;
3. arbitrary host-file write;
4. arbitrary host-file delete;
5. arbitrary host-directory creation;
6. committed artifact mutation;
7. network socket access;
8. subprocess spawn.

Two positive controls verify read-only mmap execution and private scratch writes.

## Results

Frozen boundary:

- 041-style worker handoff / unrestricted Python I/O: 8/8 adversarial invariants violated;
- file-backed handoff + confined worker: 0/8 violated;
- positive-control false rejects: 0/2.

Runtime enforcement:

- 11/11 scenarios passed;
- arbitrary file/network/subprocess I/O denials: 7/7;
- full VNC-VM file-backed execution: `copied_artifact_bytes = 0`;
- mmap zero-copy success: 1/1;
- private scratch positive control: 1/1;
- parent→worker inode/path replacement detection: 1/1;
- after an I/O-denied worker, the host successfully executes a subsequent safe worker: 1/1.

Unit coverage also checks that a project file such as `README.md` is not implicitly readable merely because the project root is on `sys.path`. Full regression: 327/327 tests pass in the split regression run; the full verbose discovery log also reports all 327 tests passing.

## What the experiment proves

042 establishes two new prototype invariants:

1. **persistent artifact handoff need not duplicate model bytes per worker** — the host can verify a committed file by streaming digest, hand only file identity metadata to the child, and let a trusted loader consume the same file through read-only mmap;
2. **trusted Python loader I/O can be default-denied at a worker policy boundary** — common file/network/subprocess attempts fail without modifying host files or the committed artifact, while private scratch and verified-artifact reads remain usable.

These properties compose with the earlier publisher/release/artifact/bundle/resource/runtime-budget/worker-containment layers; they do not replace them.

## What it does not prove

The Python audit hook is intentionally **not described as a complete operating-system sandbox**:

- native extensions or malicious native code may issue syscalls outside Python audit coverage;
- a same-user process outside the worker can still mutate cache files unless prevented by a stronger OS/filesystem policy;
- mmap/page-fault behavior is not a proof of zero physical-copy I/O inside the kernel or device driver; the claim is specifically that VNC-VM no longer creates a second full artifact file/`bytes` copy for worker handoff;
- the current prototype still streams the whole artifact for SHA-256 verification in the host and again in the worker before mmap; this removes duplicate storage/materialization, not verification I/O cost. A future immutable-cache attestation/file-seal strategy is needed to avoid repeated multi-GB rehashing without weakening identity;
- no macOS Sandbox profile, Linux Landlock/seccomp/user namespace, Windows AppContainer/Job Object or filesystem ACL proof is claimed;
- network namespaces and DNS/socket policy are not enforced below Python;
- GPU/VRAM/device access remains outside this I/O policy.

The next research step should therefore move the same file-backed worker protocol under a platform-specific OS sandbox/least-privilege backend rather than treating Python audit hooks as the final confinement layer.
