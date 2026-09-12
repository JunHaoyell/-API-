from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from vdnc_vm.capability_dataflow import CapabilityDataflowProgram, InMemoryDataflowHost
from vdnc_vm.portable_capability import PortableCapabilityLease


def _digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


PRODUCER_CAPABILITY = "neural.text.extract.integer"
PRODUCER_PROFILE = "vdnc.text.extract.integer.v1"
PRODUCER_CONTRACT = _digest({
    "capability_id": PRODUCER_CAPABILITY,
    "locality": "local_only",
    "output": {"value": "integer"},
    "semantic_profile_id": PRODUCER_PROFILE,
})

CONSUMER_CAPABILITY = "neural.text.transform.integer"
CONSUMER_PROFILE = "vdnc.text.transform.integer.v1"
CONSUMER_CONTRACT = _digest({
    "capability_id": CONSUMER_CAPABILITY,
    "locality": "local_only",
    "input": {"value": "integer"},
    "output": {"result": "integer"},
    "semantic_profile_id": CONSUMER_PROFILE,
})


def lease_for(slot: str, label: str) -> PortableCapabilityLease:
    if slot == "producer":
        cap, contract, profile = PRODUCER_CAPABILITY, PRODUCER_CONTRACT, PRODUCER_PROFILE
    elif slot == "consumer":
        cap, contract, profile = CONSUMER_CAPABILITY, CONSUMER_CONTRACT, CONSUMER_PROFILE
    else:
        raise ValueError(slot)
    return PortableCapabilityLease(
        capability_id=cap,
        contract_digest=contract,
        semantic_profile_id=profile,
        semantic_evidence_digest=_digest({"slot": slot, "label": label, "semantic": "verified"}),
        opaque_handle=_digest({"slot": slot, "label": label})[:32],
    )


def composed_program(source_text: str = "The verified ticket number is 7.") -> CapabilityDataflowProgram:
    return CapabilityDataflowProgram.from_dict({
        "version": "vdnc-cap-isa/0.2",
        "slots": [
            {
                "name": "producer",
                "capability_id": PRODUCER_CAPABILITY,
                "contract_digest": PRODUCER_CONTRACT,
                "semantic_profile_id": PRODUCER_PROFILE,
            },
            {
                "name": "consumer",
                "capability_id": CONSUMER_CAPABILITY,
                "contract_digest": CONSUMER_CONTRACT,
                "semantic_profile_id": CONSUMER_PROFILE,
            },
        ],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "producer", "dst": "%producer_lease"}},
            {"op": "cap.bind", "args": {"slot": "consumer", "dst": "%consumer_lease"}},
            {"op": "cap.invoke", "args": {
                "lease": "%producer_lease",
                "dst": "%raw_extract",
                "request": {"payload": {
                    "prompt": f"Extract the integer ticket number from this text: {source_text}",
                    "response_shape": {"value": "integer"},
                }},
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw_extract",
                "dst": "%verified_extract",
                "rules": [
                    {"type": "json_object"},
                    {"type": "exact_keys", "value": ["value"]},
                ],
            }},
            {"op": "cap.invoke", "args": {
                "lease": "%consumer_lease",
                "dst": "%raw_transform",
                "request": {"payload": {
                    "prompt": "Copy the verified input integer into the result field. Do not infer a different number.",
                    "input": {"$ref": "%verified_extract"},
                    "response_shape": {"result": "integer"},
                }},
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw_transform",
                "dst": "%verified_transform",
                "rules": [
                    {"type": "json_object"},
                    {"type": "exact_keys", "value": ["result"]},
                    {
                        "type": "field_equals_ref",
                        "path": "result",
                        "expected": {"$ref": "%verified_extract", "path": "value"},
                    },
                ],
            }},
            {"op": "ret", "args": {"src": "%verified_transform"}},
        ],
    })


def host_for(
    producer_lease: PortableCapabilityLease,
    consumer_lease: PortableCapabilityLease,
    *,
    producer_provider: str,
    consumer_provider: str,
    produced_value: int = 7,
    consumer_delta: int = 0,
) -> InMemoryDataflowHost:
    host = InMemoryDataflowHost()
    host.register(
        producer_lease,
        provider_id=producer_provider,
        handler=lambda request: {"value": produced_value},
    )

    def consume(request: Mapping[str, Any]) -> dict[str, int]:
        input_value = int(request["payload"]["input"]["value"])
        return {"result": input_value + consumer_delta}

    host.register(consumer_lease, provider_id=consumer_provider, handler=consume)
    return host
