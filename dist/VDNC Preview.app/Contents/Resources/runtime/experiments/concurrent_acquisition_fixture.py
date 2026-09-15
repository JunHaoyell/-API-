from __future__ import annotations

from vdnc_vm.acquisition import ArtifactChunkPlan
from vdnc_vm.artifacts import ArtifactDescriptor


def payload(version: str = "A") -> bytes:
    # Large enough to exercise multiple transport and verified chunks while
    # remaining tiny/reproducible for the research suite.
    return (f"VNCVM-EXP031-{version}|".encode("ascii") + bytes(range(64))) * 4


def descriptor(data: bytes | None = None, *, artifact_id: str = "artifact:concurrent") -> ArtifactDescriptor:
    raw = payload() if data is None else data
    return ArtifactDescriptor.from_bytes(
        artifact_id,
        raw,
        role="model",
        media_type="application/octet-stream",
    )


def chunk_plan(data: bytes | None = None, *, artifact_id: str = "artifact:concurrent", chunk_size: int = 32) -> ArtifactChunkPlan:
    raw = payload() if data is None else data
    return ArtifactChunkPlan.from_bytes(descriptor(raw, artifact_id=artifact_id), raw, chunk_size=chunk_size)
