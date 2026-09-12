from __future__ import annotations

import hashlib

from vdnc_vm.capability_isa import CapabilityISAProgram, InMemoryCapabilityHost
from vdnc_vm.portable_capability import PortableCapabilityLease

CONTRACT_DIGEST = "08d6ac0b7057d31ee9dde5eb668b84f1c66fd64d275c09c3d76ed50df0c8ca57"
SEMANTIC_PROFILE = "vdnc.text.generate.structured.v1"


def generic_program(prompt: str = "Return an object whose integer value is exactly 7.") -> CapabilityISAProgram:
    return CapabilityISAProgram.from_dict({
        "version": "vdnc-cap-isa/0.1",
        "slots": [{
            "name": "textgen",
            "capability_id": "neural.text.generate",
            "contract_digest": CONTRACT_DIGEST,
            "semantic_profile_id": SEMANTIC_PROFILE,
        }],
        "instructions": [
            {"op": "cap.bind", "args": {"slot": "textgen", "dst": "%lease"}},
            {"op": "cap.invoke", "args": {
                "lease": "%lease", "dst": "%raw",
                "request": {"payload": {"prompt": prompt, "response_shape": {"value": "integer"}}},
            }},
            {"op": "cap.verify", "args": {
                "src": "%raw", "dst": "%verified",
                "rules": [
                    {"type": "json_object"},
                    {"type": "exact_keys", "value": ["value"]},
                    {"type": "field_equals", "path": "value", "value": 7},
                ],
            }},
            {"op": "ret", "args": {"src": "%verified"}},
        ],
    })


def lease_for(label: str) -> PortableCapabilityLease:
    handle = hashlib.sha256(("vdnc-exp051:" + label).encode()).hexdigest()[:32]
    return PortableCapabilityLease(
        capability_id="neural.text.generate",
        contract_digest=CONTRACT_DIGEST,
        semantic_profile_id=SEMANTIC_PROFILE,
        semantic_evidence_digest=hashlib.sha256(("evidence:" + label).encode()).hexdigest(),
        opaque_handle=handle,
    )


def host_for(lease: PortableCapabilityLease, provider_id: str, *, value: int = 7) -> InMemoryCapabilityHost:
    host = InMemoryCapabilityHost()
    host.register(lease, provider_id=provider_id, handler=lambda request: {"value": value})
    return host
