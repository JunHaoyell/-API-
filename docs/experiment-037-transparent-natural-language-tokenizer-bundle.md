# Experiment 037 — Transparent Natural-Language Tokenizer Bundle

## Goal

Experiment 036 proved that VNC-VM can transparently acquire, verify, cache and execute a real public BERT-Tiny safetensors checkpoint, but the application still had to provide BERT token IDs. That leaks model-specific knowledge across the capability boundary: callers must know the vocabulary, special-token IDs and tokenizer algorithm before they can request the capability.

Experiment 037 removes that requirement. The application now supplies only natural-language text. The implementation bundle contains both the pretrained Transformer checkpoint and a content-bound BERT uncased WordPiece vocabulary. The trusted loader tokenizes verified text input from the verified vocab snapshot and then executes the same two-layer BERT forward path established by Experiment 036.

## Abstract capability

`neural.transformer.text-probe`

Input:

```json
{"text": "Hello, world! How are you today?"}
```

Output:

```text
sha256:<fingerprint of final CLS hidden vector>
```

The application does not supply `token_ids`, tokenizer paths, vocabulary files or special-token IDs.

## Public artifacts

The implementation binds two immutable artifacts:

1. BERT-Tiny `model.safetensors`
   - 17,547,912 bytes
   - SHA-256 `b391e2516fa40bbc82ed240b30d3f418b7c5a73cda4a336793f5faac9007736c`
2. Standard BERT uncased `vocab.txt`
   - 231,508 bytes
   - 30,522 tokens
   - SHA-256 `07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3`

The vocabulary digest is pinned independently from its download URL. A mirror may serve the same bytes without changing execution authority; a source serving different bytes cannot satisfy the ArtifactDescriptor.

## Trusted tokenizer/runtime

`vdnc.bert-tiny-wordpiece-text-probe/v1` consumes exactly two VM-provided verified snapshots with roles `model` and `tokenizer`.

The tokenizer path implements the BERT uncased pipeline required for the experiment:

1. Unicode/control/whitespace cleaning;
2. Chinese-character boundary spacing;
3. lower-casing;
4. accent stripping;
5. punctuation splitting;
6. greedy longest-match-first WordPiece;
7. `[UNK]` fallback;
8. `[CLS]` and `[SEP]` insertion;
9. fail-closed if the sequence would exceed 512 model positions.

It validates that the vocabulary contains exactly 30,522 unique entries and that `[PAD]`, `[UNK]`, `[CLS]`, `[SEP]` and `[MASK]` have the standard IDs 0/100/101/102/103.

After tokenization, the loader passes only the verified model snapshot and generated token IDs into the Experiment 036 BERT-Tiny neural path. No Hugging Face high-level tokenizer/model loader participates in acquisition or execution.

## Reference tokenizer check

The sentence:

```text
Hello, world! How are you today?
```

must produce:

```text
[101, 7592, 1010, 2088, 999, 2129, 2024, 2017, 2651, 1029, 102]
```

This provides a fixed interoperability check that natural-language preprocessing is no longer application-supplied.

## Distribution lifecycle

Cold cache:

```text
text request
  -> signed capability/release verification
  -> model missing + vocab missing
  -> HTTPS acquisition of both artifacts
  -> size/SHA-256 verification
  -> persistent cache
  -> complete two-artifact bundle publication
  -> WordPiece tokenization
  -> BERT forward
  -> verified output
```

Warm cache must open no artifact source. A newly constructed registry with no source configuration must still tokenize and execute from persistent cache.

## Local validation

The development environment uses a synthetic BERT-Tiny-shaped safetensors checkpoint and a synthetic 30,522-entry vocabulary to exercise the identical VNC execution path without depending on an external model host.

Six Experiment 037 tests cover:

- exact known-sentence token IDs;
- natural-language-only task input;
- model+vocab cold acquisition followed by offline restart;
- tokenizer cache tamper rejection before neural inference;
- uncased accent normalization;
- overlength WordPiece input rejection before neural inference.

The full suite is 274/274 green in the development environment.

## Public reproduction

Run:

```bash
python3 -m experiments.reproduce_experiment_037
```

The public leg is considered successful only if:

- cold cache obtains exactly two artifacts: model + vocabulary;
- model and vocab bytes match their pinned descriptors;
- caller input contains natural-language `text`, not token IDs;
- the known sentence maps to the expected BERT IDs;
- tokenizer calls and Transformer inference calls are non-zero;
- multiple natural-language probes produce more than one neural fingerprint;
- warm execution performs zero additional HTTP requests;
- a new registry without sources tokenizes and executes offline with the same output;
- external AI API calls remain zero;
- all unit tests remain green.

## Non-claims

Experiment 037 does not yet provide text generation, chat, masked-language-model logits, task-quality evaluation, browser/WebGPU execution, automatic implementation selection or device-aware model routing. It proves that a tokenizer can be treated as a verified implementation artifact and hidden behind the same capability abstraction as the model itself.

The next major usability boundary should move from a fixed explicitly named implementation to capability resolution: the application should request `neural.transformer.text-probe` without naming `bert-tiny`, and the runtime should select an eligible implementation based on installed/cache/device/resource policy.
