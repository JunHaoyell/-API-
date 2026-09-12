from __future__ import annotations

import json

from vdnc_vm.acquisition import ArtifactChunkPlan
from vdnc_vm.artifacts import ArtifactDescriptor


def program_payload(version: str = "2") -> bytes:
    # Keep the executable JSON schema exactly as required by the trusted loader,
    # but add insignificant trailing JSON whitespace so crash/resume tests span
    # multiple fixed chunks.
    core = json.dumps(
        {"program_version": "vdnc.json-output/v1", "output": version},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return core + (b" " * 96)


def descriptor(payload: bytes | None = None) -> ArtifactDescriptor:
    payload = program_payload() if payload is None else payload
    return ArtifactDescriptor.from_bytes(
        "artifact:persistent-candidate",
        payload,
        role="program",
        media_type="application/vnd.vdnc.executable+json",
    )


def chunk_plan(payload: bytes | None = None, *, chunk_size: int = 16) -> ArtifactChunkPlan:
    payload = program_payload() if payload is None else payload
    return ArtifactChunkPlan.from_bytes(descriptor(payload), payload, chunk_size=chunk_size)
