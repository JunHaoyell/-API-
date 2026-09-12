# Experiment 053 — Verification-Gated Branch Join

Experiment 052 proved a linear neural dataflow: one verified neural result may enter a second neural capability. Experiment 053 asks what happens when a program fans out into multiple neural branches and later converges. The safety condition is stricter than register availability: **the join may execute only after every declared branch value has passed verification**.

## ISA v0.3

`vdnc-cap-isa/0.3` adds one deterministic instruction:

```json
{
  "op": "cap.join",
  "args": {
    "inputs": {
      "left": {"$ref": "%verified_left"},
      "right": {"$ref": "%verified_right"}
    },
    "dst": "%verified_join"
  }
}
```

Every join input must be a direct reference to a distinct `verified` register. Empty joins, constants, nested references, unknown or forward references, RAW values, lease values, repeated source registers, provider metadata and vendor opcodes are rejected statically. A v0.2 program cannot use `cap.join`; existing v0.2 programs remain accepted and the Experiment 052 canonical digest remains unchanged.

The join creates a verified aggregate because it only packages already verified values. It performs no neural inference and makes no new semantic claim. The reference VM executes the branching DAG sequentially; Experiment 053 does not claim parallel scheduling.

## Failure isolation and partial evidence

If one branch fails `cap.verify`, execution stops at that instruction. The join and downstream neural consumer are not invoked. The VM raises a structured `CapabilityDataflowExecutionError` containing:

- the program digest and exact failed instruction;
- the number of neural invocations completed;
- a partial execution-graph digest and verification-chain digest;
- digests for registers that had already reached `verified` state;
- the name of the failed RAW register.

The public failure object does not serialize the failed RAW value or provider/model/backend/opaque-handle identity. Its value digest still provides equality/integrity evidence and is not a confidentiality mechanism against low-entropy guessing.

## Canonical program

The canonical v0.3 program binds three logical capability leases. The left branch returns `{"value":3}`, the right branch returns `{"value":4}`, and each output is independently verified before `cap.join`. A third capability receives the verified aggregate and returns `{"result":7}`. The final `field_sum_refs` rule verifies that the result equals the sum of the two verified branch values.

Canonical program digest:

`6e7e95a3b1dda74f156be0b0f38658909d8a671c4ae6e7ffdbcfae4deba17a2c`

## Results

The frozen boundary contains eight adversarial programs and two positive controls. A register-presence fan-in baseline fails 8/8 adversarial cases. The verification-gated v0.3 verifier fails 0/8 and has 0/2 false rejects. The runtime/static enforcement suite passes 22/22.

The failed-branch control executes exactly the left and right producers, stops at right-branch verification, preserves only the successful left branch's verified-register digest, and never calls the consumer. A downstream consumer that returns 8 instead of the verified sum 7 is rejected by relational verification.

The target Apple Silicon Mac live run used Chrome 152.0.7977.84. A disposable session first passed the structured readiness challenge while the browser context was offline. Three independently created capability sessions then ran in `left`, `right`, `consumer` order while the browser context remained offline. They returned `{"value":3}`, `{"value":4}`, and `{"result":7}`. The public result was provider-free, and the page observed zero external requests.

Live evidence records:

- program digest `6e7e95a3b1dda74f156be0b0f38658909d8a671c4ae6e7ffdbcfae4deba17a2c`;
- execution graph digest `cb005087206c8cb6c802b660549641803c4b5b6a719ba6db966e777ea09f3aa3`;
- verification chain digest `9ae1abf9f4559a8885ef470587f445be1a5678bc8c2483617c7177d0f029ace5`;
- three capability invocations and zero external AI API calls.

The full project regression passes 464/464 with one expected conditional skip because ONNX Runtime is installed. The exact deterministic and live evidence is under `reproduction-053/`.

## Claim boundary

Experiment 053 is frozen for verified sequential multi-branch fan-in and fail-closed partial execution evidence, including one real three-session local Chrome execution on the target host. Browser-context offline evidence is not packet-level isolation. The experiment does not establish parallel scheduling, cancellation of concurrently running branches, dynamic joins, cross-OS behavior, or confidentiality of digest-attested low-entropy outputs.
