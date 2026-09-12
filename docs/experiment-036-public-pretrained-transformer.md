# Experiment 036 — Public Pretrained Transformer Integration

## Goal

Experiment 035 proved that the VNC-VM can acquire, verify, persist and execute a real learned neural model, but that model used a project-specific tiny MLP format. Experiment 036 moves the execution boundary to a standard public Transformer checkpoint in `safetensors` format.

The reference target is the public `gtvfrog/BERT-Tiny` checkpoint at commit `685ea533f744e3f2ab19c7437721ad10e0dcbd45`. Its public metadata describes a `BertModel` with hidden size 128, two Transformer layers, two attention heads, intermediate size 512, max position length 512, and vocabulary size 30,522. The pinned `model.safetensors` artifact is 17,547,912 bytes with SHA-256 `b391e2516fa40bbc82ed240b30d3f418b7c5a73cda4a336793f5faac9007736c`.

## Capability

Experiment 036 adds the abstract capability:

`neural.transformer.probe`

Input is a non-empty sequence of BERT token IDs. Output is a `sha256:<64 hex>` fingerprint of the final `[CLS]` hidden vector.

This intentionally separates Transformer execution from natural-language tokenizer integration. Tokenizer acquisition and ordinary text input are deferred to a later experiment.

## Trusted loader

`vdnc.bert-tiny-safetensors-probe/v1` lazily requires PyTorch and safetensors. It consumes only the VM-provided, digest-verified artifact snapshot and performs the full BERT encoder forward path:

1. word + position + token-type embeddings;
2. embedding LayerNorm;
3. two layers of two-head self-attention;
4. attention residual + LayerNorm;
5. GELU feed-forward network;
6. FFN residual + LayerNorm;
7. final `[CLS]` vector;
8. SHA-256 fingerprint over the 128 float32 values.

The loader fails closed if required tensors are missing, tensor shapes do not match the pinned BERT-Tiny architecture, the artifact is not safetensors, or token IDs fall outside the declared vocabulary.

## Distribution path

The reference implementation declares only the exact artifact descriptor. It does not pre-install model bytes. On a cold cache, VNC-VM obtains the public checkpoint through the existing HTTP acquisition path, verifies exact byte length and whole-file SHA-256, publishes the implementation bundle atomically, and only then invokes the Transformer loader.

Warm-cache execution must not reopen the public model source. Reconstructing a new registry against the same persistent cache, with no source configured, must still execute the same probe offline.

## Trust boundary

The public upstream repository is the *distribution source*, not the VNC trust root. Experiment 036's reference publisher signature authorizes the pinned public checkpoint digest inside the VNC experiment. It does **not** claim that Hugging Face/gtvfrog provides an Ed25519 signature compatible with Experiment 033. Upstream publisher-native provenance remains a separate interoperability problem.

## Local verification

Because the build sandbox used to develop this experiment cannot resolve external model hosts directly, the codebase contains an end-to-end local HTTP test with a generated BERT-Tiny-shaped safetensors checkpoint. That test exercises the same capability/manifest/artifact/bundle/loader path, including cold acquisition and offline restart. The external public-checkpoint leg is intentionally left for reproduction on a normal networked host.

Run:

```bash
python3 -m experiments.reproduce_experiment_036
```

Required optional runtime dependencies:

```bash
python3 -m pip install -U torch safetensors cryptography certifi
```


### macOS Python.org TLS certificates

Experiment 036 never disables HTTPS certificate verification. The HTTP acquisition layer keeps the platform trust store and augments it with `certifi` when available. This avoids a common Python.org macOS failure where OpenSSL has not yet been connected to a CA bundle.

For a Python.org installation, you can also run `/Applications/Python 3.14/Install Certificates.command`. If an enterprise proxy performs TLS inspection, point `VDNC_CA_BUNDLE` at the operator-provided CA bundle rather than disabling verification.

A one-off equivalent reproduction command is:

```bash
python3 -m pip install -U certifi
SSL_CERT_FILE="$(python3 -m certifi)" python3 -m experiments.reproduce_experiment_036
```

## Success criteria

The public reproduction is considered successful only if:

- cold cache causes exactly one model artifact acquisition;
- the fetched artifact matches the pinned 17,547,912-byte descriptor and SHA-256;
- multiple probe inputs perform real Transformer inference and yield at least two distinct fingerprints;
- same-process warm execution performs no additional HTTP request;
- a newly constructed registry with no model source executes from persistent cache and reproduces the same fingerprint;
- external AI API calls remain zero;
- the complete unit-test suite remains green.

## Non-claims

Experiment 036 does not yet prove natural-language tokenization, generation, chat quality, WebGPU/browser execution, model selection across heterogeneous devices, or native upstream publisher signatures. It is specifically the first standard public pretrained Transformer checkpoint integration milestone.
