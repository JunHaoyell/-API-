from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable


class ArtifactError(ValueError):
    """Base error for artifact descriptors, storage, and trusted loaders."""


class ArtifactUnavailableError(ArtifactError):
    """Raised when a manifest-bound artifact is not installed locally."""


class ArtifactIntegrityError(ArtifactError):
    """Raised when installed bytes no longer match their content descriptor."""


class ArtifactLoaderError(ArtifactError):
    """Raised when a trusted VM loader is unavailable or rejects the snapshot."""


_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True)
class ArtifactDescriptor:
    """Content identity for one immutable implementation artifact.

    ``role`` describes how the implementation consumes the file (for example
    model, tokenizer, adapter, program).  The digest binds bytes; it does not
    authenticate who published them.
    """

    artifact_id: str
    role: str
    media_type: str
    sha256: str
    size_bytes: int
    descriptor_version: str = "1"

    @classmethod
    def from_bytes(
        cls,
        artifact_id: str,
        payload: bytes,
        *,
        role: str,
        media_type: str,
    ) -> "ArtifactDescriptor":
        for field_name, value in (
            ("artifact_id", artifact_id),
            ("role", role),
            ("media_type", media_type),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ArtifactError(f"artifact.{field_name} must be a non-empty string")
        if not isinstance(payload, bytes):
            raise ArtifactError("artifact payload must be immutable bytes")
        return cls(
            artifact_id=artifact_id,
            role=role,
            media_type=media_type,
            sha256="sha256:" + hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            descriptor_version="1",
        )

    @classmethod
    def from_dict(cls, data: Any) -> "ArtifactDescriptor":
        if not isinstance(data, dict):
            raise ArtifactError("artifact descriptor must be an object")
        allowed = {
            "descriptor_version",
            "artifact_id",
            "role",
            "media_type",
            "sha256",
            "size_bytes",
        }
        extra = set(data) - allowed
        missing = allowed - set(data)
        if extra:
            raise ArtifactError(f"artifact descriptor has unknown fields: {sorted(extra)}")
        if missing:
            raise ArtifactError(f"artifact descriptor is missing fields: {sorted(missing)}")
        if data.get("descriptor_version") != "1":
            raise ArtifactError("artifact.descriptor_version must equal '1'")
        for field_name in ("artifact_id", "role", "media_type"):
            value = data.get(field_name)
            if not isinstance(value, str) or not value.strip():
                raise ArtifactError(f"artifact.{field_name} must be a non-empty string")
        digest = data.get("sha256")
        if not isinstance(digest, str) or _DIGEST_RE.fullmatch(digest) is None:
            raise ArtifactError("artifact.sha256 must be lowercase sha256:<64 hex>")
        size = data.get("size_bytes")
        if type(size) is not int or size < 0:
            raise ArtifactError("artifact.size_bytes must be a non-negative integer")
        return cls(
            artifact_id=data["artifact_id"],
            role=data["role"],
            media_type=data["media_type"],
            sha256=digest,
            size_bytes=size,
            descriptor_version="1",
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "descriptor_version": self.descriptor_version,
            "artifact_id": self.artifact_id,
            "role": self.role,
            "media_type": self.media_type,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }

    def verify(self, payload: bytes) -> None:
        if not isinstance(payload, bytes):
            raise ArtifactIntegrityError(
                f"artifact {self.artifact_id!r} is not stored as immutable bytes"
            )
        if len(payload) != self.size_bytes:
            raise ArtifactIntegrityError(
                f"artifact {self.artifact_id!r} size mismatch: "
                f"expected {self.size_bytes}, got {len(payload)}"
            )
        actual = "sha256:" + hashlib.sha256(payload).hexdigest()
        if actual != self.sha256:
            raise ArtifactIntegrityError(
                f"artifact {self.artifact_id!r} digest mismatch: "
                f"expected {self.sha256}, got {actual}"
            )


@dataclass(frozen=True)
class ArtifactSnapshot:
    descriptor: ArtifactDescriptor
    payload: bytes


@dataclass(frozen=True)
class ArtifactFileSnapshot:
    """Verified reference to one immutable committed artifact file.

    Experiment 042 uses this form for isolated workers so a persistent model does
    not need to be copied into a per-worker temporary directory. ``device`` and
    ``inode`` bind the handoff to the exact file object verified by the parent;
    the child re-checks them and the full descriptor digest before loader use.
    """

    descriptor: ArtifactDescriptor
    path: str
    device: int
    inode: int
    size_bytes: int
    # Experiment 043: a trusted host may bind this file identity to a locally
    # authenticated cache-attestation record.  When present, the worker can
    # validate the immutable stat tuple instead of rescanning the full model.
    verification_mode: str = "full_hash"
    mtime_ns: int | None = None
    ctime_ns: int | None = None
    attestation_digest: str | None = None


@dataclass
class ArtifactStore:
    """Local artifact cache used by the prototype runtime.

    ``payloads`` is the committed cache visible to snapshot()/loaders.
    ``staging`` is a separate, non-executable acquisition area introduced by
    experiment 027. A staged payload is published only after descriptor
    verification succeeds, preserving the previous committed payload on failure.
    """

    payloads: dict[str, bytes] = field(default_factory=dict)
    staging: dict[str, bytearray] = field(default_factory=dict)
    staging_bindings: dict[str, tuple[str, str, int]] = field(default_factory=dict)
    staging_counter: int = 0
    # Experiment 028: complete, individually verified chunks may survive an
    # interrupted acquisition. They are still non-executable and are bound to
    # both final artifact identity and the chunk-plan digest.
    resume_chunks: dict[str, list[bytes]] = field(default_factory=dict)
    resume_bindings: dict[str, tuple[str, str, int, str]] = field(default_factory=dict)
    # Transport metadata (for example a strong HTTP ETag) is only a resume hint.
    # It is never consulted by snapshot()/loaders and never grants execution authority.
    resume_transport: dict[str, dict[str, str]] = field(default_factory=dict)

    def install(self, descriptor: ArtifactDescriptor, payload: bytes) -> None:
        if descriptor.artifact_id in self.payloads:
            raise ArtifactError(f"artifact {descriptor.artifact_id!r} is already installed")
        descriptor.verify(payload)
        self.payloads[descriptor.artifact_id] = bytes(payload)

    def snapshot(self, descriptor: ArtifactDescriptor) -> ArtifactSnapshot:
        try:
            payload = self.payloads[descriptor.artifact_id]
        except KeyError as exc:
            raise ArtifactUnavailableError(
                f"artifact {descriptor.artifact_id!r} is not installed"
            ) from exc
        descriptor.verify(payload)
        # bytes are immutable; the loader receives exactly what was verified.
        return ArtifactSnapshot(descriptor=descriptor, payload=payload)

    def begin_staging(self, descriptor: ArtifactDescriptor) -> str:
        self.staging_counter += 1
        token = f"stage:{self.staging_counter}:{descriptor.artifact_id}"
        self.staging[token] = bytearray()
        self.staging_bindings[token] = (
            descriptor.artifact_id, descriptor.sha256, descriptor.size_bytes
        )
        return token

    def append_staging(self, token: str, chunk: bytes) -> None:
        if token not in self.staging:
            raise ArtifactError(f"unknown artifact staging token {token!r}")
        if not isinstance(chunk, bytes):
            raise ArtifactError("artifact staging chunks must be bytes")
        self.staging[token].extend(chunk)

    def staged_size(self, token: str) -> int:
        try:
            return len(self.staging[token])
        except KeyError as exc:
            raise ArtifactError(f"unknown artifact staging token {token!r}") from exc

    def has_staging(self, token: str) -> bool:
        return token in self.staging

    def abort_staging(self, token: str) -> None:
        self.staging.pop(token, None)
        self.staging_bindings.pop(token, None)

    def begin_resume(self, descriptor: ArtifactDescriptor, chunk_plan_digest: str) -> str:
        key = (
            f"resume:{descriptor.artifact_id}|{descriptor.sha256}|"
            f"{descriptor.size_bytes}|{chunk_plan_digest}"
        )
        binding = (
            descriptor.artifact_id, descriptor.sha256, descriptor.size_bytes, chunk_plan_digest
        )
        existing = self.resume_bindings.get(key)
        if existing is not None and existing != binding:
            raise ArtifactIntegrityError("resume checkpoint binding mismatch")
        self.resume_bindings[key] = binding
        self.resume_chunks.setdefault(key, [])
        return key

    def append_resume_chunk(self, key: str, chunk: bytes) -> None:
        if key not in self.resume_chunks or key not in self.resume_bindings:
            raise ArtifactError(f"unknown artifact resume checkpoint {key!r}")
        if not isinstance(chunk, bytes):
            raise ArtifactError("resume chunks must be immutable bytes")
        self.resume_chunks[key].append(bytes(chunk))

    def resume_chunks_snapshot(self, key: str) -> tuple[bytes, ...]:
        try:
            return tuple(self.resume_chunks[key])
        except KeyError as exc:
            raise ArtifactError(f"unknown artifact resume checkpoint {key!r}") from exc

    def resume_size(self, key: str) -> int:
        return sum(len(chunk) for chunk in self.resume_chunks_snapshot(key))

    def set_resume_transport_metadata(self, key: str, metadata: dict[str, str]) -> None:
        if key not in self.resume_chunks or key not in self.resume_bindings:
            raise ArtifactError(f"unknown artifact resume checkpoint {key!r}")
        if not isinstance(metadata, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in metadata.items()):
            raise ArtifactError("resume transport metadata must be a string map")
        self.resume_transport[key] = dict(metadata)

    def resume_transport_metadata(self, key: str) -> dict[str, str] | None:
        value = self.resume_transport.get(key)
        return None if value is None else dict(value)

    def clear_resume(self, key: str) -> None:
        self.resume_chunks.pop(key, None)
        self.resume_bindings.pop(key, None)
        self.resume_transport.pop(key, None)

    def resume_entries(self) -> int:
        return len(self.resume_chunks)

    def commit_staging(self, token: str, descriptor: ArtifactDescriptor) -> None:
        try:
            staged = self.staging[token]
            binding = self.staging_bindings[token]
        except KeyError as exc:
            raise ArtifactError(f"unknown artifact staging token {token!r}") from exc
        expected_binding = (descriptor.artifact_id, descriptor.sha256, descriptor.size_bytes)
        if binding != expected_binding:
            raise ArtifactIntegrityError(
                f"artifact staging token {token!r} is bound to a different descriptor"
            )
        payload = bytes(staged)
        # Verify before mutating committed state. If this raises, any previous
        # committed payload remains untouched.
        descriptor.verify(payload)
        self.payloads[descriptor.artifact_id] = payload
        self.staging.pop(token, None)
        self.staging_bindings.pop(token, None)


ArtifactLoader = Callable[[tuple[ArtifactSnapshot, ...], Any, dict[str, Any], list[str]], Any]


@dataclass
class ArtifactLoaderRegistry:
    """Trusted loader code shipped with the VM, addressed by stable loader id."""

    loaders: dict[str, ArtifactLoader] = field(default_factory=dict)
    execution_calls: int = 0

    def register(self, loader_id: str, loader: ArtifactLoader) -> None:
        if not isinstance(loader_id, str) or not loader_id.strip():
            raise ArtifactLoaderError("loader_id must be a non-empty string")
        if loader_id in self.loaders:
            raise ArtifactLoaderError(f"artifact loader {loader_id!r} is already registered")
        self.loaders[loader_id] = loader

    def execute(
        self,
        loader_id: str,
        snapshots: tuple[ArtifactSnapshot, ...],
        step: Any,
        context: dict[str, Any],
        feedback: list[str],
    ) -> Any:
        try:
            loader = self.loaders[loader_id]
        except KeyError as exc:
            raise ArtifactLoaderError(f"artifact loader {loader_id!r} is not installed") from exc
        result = loader(snapshots, step, context, feedback)
        self.execution_calls += 1
        return result


def _json_output_loader(
    snapshots: tuple[ArtifactSnapshot, ...],
    step: Any,
    context: dict[str, Any],
    feedback: list[str],
) -> Any:
    """Deterministic executable-artifact loader used by experiment 026.

    The artifact itself determines the returned value, so the bytes that pass
    digest verification are also the bytes actually consumed for execution.
    """

    del step, context, feedback
    if len(snapshots) != 1:
        raise ArtifactLoaderError("vdnc.json-output/v1 requires exactly one artifact")
    snapshot = snapshots[0]
    if snapshot.descriptor.role != "program":
        raise ArtifactLoaderError("vdnc.json-output/v1 requires artifact role 'program'")
    try:
        data = json.loads(snapshot.payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactLoaderError(f"artifact program is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"program_version", "output"}:
        raise ArtifactLoaderError(
            "artifact program must contain exactly program_version and output"
        )
    if data.get("program_version") != "vdnc.json-output/v1":
        raise ArtifactLoaderError("artifact program_version is unsupported")
    return data["output"]



def _bundle_json_output_loader(
    snapshots: tuple[ArtifactSnapshot, ...],
    step: Any,
    context: dict[str, Any],
    feedback: list[str],
) -> Any:
    """Deterministic multi-artifact loader used by experiment 032.

    Every snapshot has already passed descriptor verification. The loader
    consumes the complete tuple and takes its output from the unique ``program``
    artifact; companion bytes are intentionally opaque to the VM.
    """
    del step, context, feedback
    if len(snapshots) < 2:
        raise ArtifactLoaderError("vdnc.bundle-json/v1 requires at least two artifacts")
    programs = [item for item in snapshots if item.descriptor.role == "program"]
    if len(programs) != 1:
        raise ArtifactLoaderError("vdnc.bundle-json/v1 requires exactly one program artifact")
    # Touch every payload so execution is explicitly over the verified snapshot set.
    _ = sum(len(item.payload) for item in snapshots)
    try:
        data = json.loads(programs[0].payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactLoaderError(f"bundle program is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"program_version", "output"}:
        raise ArtifactLoaderError("bundle program must contain exactly program_version and output")
    if data.get("program_version") != "vdnc.bundle-json/v1":
        raise ArtifactLoaderError("bundle program_version is unsupported")
    return data["output"]



@dataclass
class MLPTextClassifierLoader:
    """Trusted pure-Python neural loader introduced by Experiment 035.

    This is intentionally small but it is a real neural forward pass: a binary
    bag-of-words feature vector is multiplied by learned weights, passed through
    tanh hidden units, and mapped to output logits.  The loader consumes only the
    already-verified model/tokenizer snapshots supplied by the VM.
    """

    inference_calls: int = 0
    last_logits: tuple[float, ...] = ()
    last_active_features: int = 0

    @staticmethod
    def _decode_json(snapshot: ArtifactSnapshot, *, role: str) -> dict[str, Any]:
        if snapshot.descriptor.role != role:
            raise ArtifactLoaderError(
                f"vdnc.mlp-text-classifier/v1 requires artifact role {role!r}"
            )
        try:
            value = json.loads(snapshot.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArtifactLoaderError(f"{role} artifact is not valid UTF-8 JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise ArtifactLoaderError(f"{role} artifact must decode to an object")
        return value

    @staticmethod
    def _number(value: Any, where: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ArtifactLoaderError(f"{where} must be numeric")
        result = float(value)
        if not math.isfinite(result):
            raise ArtifactLoaderError(f"{where} must be finite")
        return result

    @classmethod
    def _vector(cls, value: Any, length: int, where: str) -> list[float]:
        if not isinstance(value, list) or len(value) != length:
            raise ArtifactLoaderError(f"{where} must contain exactly {length} numbers")
        return [cls._number(item, f"{where}[{index}]") for index, item in enumerate(value)]

    @classmethod
    def _matrix(cls, value: Any, rows: int, cols: int, where: str) -> list[list[float]]:
        if not isinstance(value, list) or len(value) != rows:
            raise ArtifactLoaderError(f"{where} must contain exactly {rows} rows")
        return [cls._vector(row, cols, f"{where}[{index}]") for index, row in enumerate(value)]

    def __call__(
        self,
        snapshots: tuple[ArtifactSnapshot, ...],
        step: Any,
        context: dict[str, Any],
        feedback: list[str],
    ) -> str:
        del context, feedback
        if len(snapshots) != 2:
            raise ArtifactLoaderError("vdnc.mlp-text-classifier/v1 requires model + tokenizer artifacts")
        by_role = {item.descriptor.role: item for item in snapshots}
        if set(by_role) != {"model", "tokenizer"}:
            raise ArtifactLoaderError(
                "vdnc.mlp-text-classifier/v1 requires exactly roles 'model' and 'tokenizer'"
            )
        model = self._decode_json(by_role["model"], role="model")
        tokenizer = self._decode_json(by_role["tokenizer"], role="tokenizer")
        if set(tokenizer) != {"format", "lowercase", "token_pattern", "feature_mode", "vocabulary"}:
            raise ArtifactLoaderError("tokenizer artifact has unexpected fields")
        if tokenizer.get("format") != "vdnc.bow-tokenizer/v1":
            raise ArtifactLoaderError("tokenizer format is unsupported")
        if tokenizer.get("lowercase") is not True or tokenizer.get("feature_mode") != "binary_bow":
            raise ArtifactLoaderError("tokenizer preprocessing policy is unsupported")
        pattern = tokenizer.get("token_pattern")
        vocabulary = tokenizer.get("vocabulary")
        if not isinstance(pattern, str) or not pattern:
            raise ArtifactLoaderError("tokenizer token_pattern must be non-empty")
        try:
            token_re = re.compile(pattern)
        except re.error as exc:
            raise ArtifactLoaderError(f"tokenizer token_pattern is invalid: {exc}") from exc
        if (
            not isinstance(vocabulary, list)
            or not vocabulary
            or not all(isinstance(item, str) and item for item in vocabulary)
            or len(vocabulary) != len(set(vocabulary))
        ):
            raise ArtifactLoaderError("tokenizer vocabulary must be a unique non-empty string list")

        if set(model) != {
            "format", "architecture", "hidden_activation", "input_size", "hidden_size", "labels", "weights"
        }:
            raise ArtifactLoaderError("model artifact has unexpected fields")
        if model.get("format") != "vdnc.mlp-text-classifier/v1":
            raise ArtifactLoaderError("model format is unsupported")
        if model.get("architecture") != "bag_of_words_mlp" or model.get("hidden_activation") != "tanh":
            raise ArtifactLoaderError("model architecture is unsupported")
        input_size = model.get("input_size")
        hidden_size = model.get("hidden_size")
        labels = model.get("labels")
        if type(input_size) is not int or input_size != len(vocabulary):
            raise ArtifactLoaderError("model input_size does not match tokenizer vocabulary")
        if type(hidden_size) is not int or hidden_size < 1 or hidden_size > 4096:
            raise ArtifactLoaderError("model hidden_size is invalid")
        if (
            not isinstance(labels, list)
            or len(labels) < 2
            or not all(isinstance(item, str) and item for item in labels)
            or len(labels) != len(set(labels))
        ):
            raise ArtifactLoaderError("model labels must be a unique string list")
        weights = model.get("weights")
        if not isinstance(weights, dict) or set(weights) != {"w1", "b1", "w2", "b2"}:
            raise ArtifactLoaderError("model weights are incomplete")
        w1 = self._matrix(weights["w1"], hidden_size, input_size, "weights.w1")
        b1 = self._vector(weights["b1"], hidden_size, "weights.b1")
        w2 = self._matrix(weights["w2"], len(labels), hidden_size, "weights.w2")
        b2 = self._vector(weights["b2"], len(labels), "weights.b2")

        text = getattr(step, "input", {}).get("text")
        if not isinstance(text, str) or not text.strip():
            raise ArtifactLoaderError("neural text classifier requires non-empty step.input.text")
        token_set = set(token_re.findall(text.lower()))
        features = [1.0 if token in token_set else 0.0 for token in vocabulary]
        hidden = [
            math.tanh(sum(weight * feature for weight, feature in zip(row, features)) + bias)
            for row, bias in zip(w1, b1)
        ]
        logits = tuple(
            sum(weight * value for weight, value in zip(row, hidden)) + bias
            for row, bias in zip(w2, b2)
        )
        best = max(range(len(logits)), key=logits.__getitem__)
        self.inference_calls += 1
        self.last_logits = logits
        self.last_active_features = int(sum(features))
        return labels[best]



@dataclass
class BertTinySafetensorsProbeLoader:
    """Minimal trusted BERT-Tiny runtime for Experiment 036.

    The loader consumes a *verified* safetensors checkpoint and performs the
    complete BERT encoder forward pass for the compact L=2/H=128/A=2 model.
    It intentionally accepts token ids rather than natural language text so the
    experiment isolates public Transformer model execution from tokenizer
    integration (planned separately). The returned value is a SHA-256 fingerprint
    of the final [CLS] hidden vector, making output compact while still depending
    on all neural layers and the exact checkpoint bytes.
    """

    inference_calls: int = 0
    last_sequence_length: int = 0
    last_cls_norm: float = 0.0

    @staticmethod
    def _deps():
        try:
            import torch
            import torch.nn.functional as F
            from safetensors.torch import load as load_safetensors
        except ImportError as exc:
            raise ArtifactLoaderError(
                "vdnc.bert-tiny-safetensors-probe/v1 requires torch and safetensors"
            ) from exc
        return torch, F, load_safetensors

    @staticmethod
    def _tensor(state: dict[str, Any], name: str):
        # BertModel checkpoints normally use unprefixed keys. Some wrappers save
        # the same model under a `bert.` prefix; accepting either does not weaken
        # artifact identity because the exact checkpoint bytes are hash-bound.
        if name in state:
            return state[name]
        prefixed = "bert." + name
        if prefixed in state:
            return state[prefixed]
        raise ArtifactLoaderError(f"BERT checkpoint is missing tensor {name!r}")

    def __call__(
        self,
        snapshots: tuple[ArtifactSnapshot, ...],
        step: Any,
        context: dict[str, Any],
        feedback: list[str],
    ) -> str:
        del context, feedback
        if len(snapshots) != 1 or snapshots[0].descriptor.role != "model":
            raise ArtifactLoaderError(
                "vdnc.bert-tiny-safetensors-probe/v1 requires exactly one model artifact"
            )
        snapshot = snapshots[0]
        if snapshot.descriptor.media_type != "application/x-safetensors":
            raise ArtifactLoaderError("BERT-Tiny probe requires application/x-safetensors")

        token_ids = getattr(step, "input", {}).get("token_ids")
        if (
            not isinstance(token_ids, list)
            or not token_ids
            or len(token_ids) > 512
            or any(type(item) is not int or item < 0 or item >= 30522 for item in token_ids)
        ):
            raise ArtifactLoaderError(
                "BERT-Tiny probe requires 1..512 integer token_ids in [0, 30522)"
            )

        torch, F, load_safetensors = self._deps()
        try:
            state = load_safetensors(snapshot.payload)
        except Exception as exc:
            raise ArtifactLoaderError(f"invalid safetensors checkpoint: {exc}") from exc

        # Fail closed on the public BERT-Tiny architecture used by the experiment.
        word = self._tensor(state, "embeddings.word_embeddings.weight")
        position = self._tensor(state, "embeddings.position_embeddings.weight")
        token_type = self._tensor(state, "embeddings.token_type_embeddings.weight")
        if tuple(word.shape) != (30522, 128):
            raise ArtifactLoaderError(f"unexpected BERT word embedding shape {tuple(word.shape)}")
        if tuple(position.shape) != (512, 128):
            raise ArtifactLoaderError(f"unexpected BERT position embedding shape {tuple(position.shape)}")
        if tuple(token_type.shape) != (2, 128):
            raise ArtifactLoaderError(f"unexpected BERT token-type embedding shape {tuple(token_type.shape)}")

        with torch.no_grad():
            ids = torch.tensor([token_ids], dtype=torch.long)
            seq_len = len(token_ids)
            pos = torch.arange(seq_len, dtype=torch.long).unsqueeze(0)
            types = torch.zeros_like(ids)
            hidden = word[ids] + position[pos] + token_type[types]
            hidden = F.layer_norm(
                hidden,
                (128,),
                self._tensor(state, "embeddings.LayerNorm.weight"),
                self._tensor(state, "embeddings.LayerNorm.bias"),
                1e-12,
            )

            num_heads = 2
            head_dim = 64
            for layer in range(2):
                base = f"encoder.layer.{layer}"
                q = F.linear(
                    hidden,
                    self._tensor(state, base + ".attention.self.query.weight"),
                    self._tensor(state, base + ".attention.self.query.bias"),
                )
                k = F.linear(
                    hidden,
                    self._tensor(state, base + ".attention.self.key.weight"),
                    self._tensor(state, base + ".attention.self.key.bias"),
                )
                v = F.linear(
                    hidden,
                    self._tensor(state, base + ".attention.self.value.weight"),
                    self._tensor(state, base + ".attention.self.value.bias"),
                )
                q = q.view(1, seq_len, num_heads, head_dim).transpose(1, 2)
                k = k.view(1, seq_len, num_heads, head_dim).transpose(1, 2)
                v = v.view(1, seq_len, num_heads, head_dim).transpose(1, 2)
                scores = torch.matmul(q, k.transpose(-1, -2)) / math.sqrt(head_dim)
                probs = torch.softmax(scores, dim=-1)
                attn = torch.matmul(probs, v).transpose(1, 2).contiguous().view(1, seq_len, 128)
                attn = F.linear(
                    attn,
                    self._tensor(state, base + ".attention.output.dense.weight"),
                    self._tensor(state, base + ".attention.output.dense.bias"),
                )
                hidden = F.layer_norm(
                    hidden + attn,
                    (128,),
                    self._tensor(state, base + ".attention.output.LayerNorm.weight"),
                    self._tensor(state, base + ".attention.output.LayerNorm.bias"),
                    1e-12,
                )
                intermediate = F.linear(
                    hidden,
                    self._tensor(state, base + ".intermediate.dense.weight"),
                    self._tensor(state, base + ".intermediate.dense.bias"),
                )
                intermediate = F.gelu(intermediate, approximate="none")
                output = F.linear(
                    intermediate,
                    self._tensor(state, base + ".output.dense.weight"),
                    self._tensor(state, base + ".output.dense.bias"),
                )
                hidden = F.layer_norm(
                    hidden + output,
                    (128,),
                    self._tensor(state, base + ".output.LayerNorm.weight"),
                    self._tensor(state, base + ".output.LayerNorm.bias"),
                    1e-12,
                )

            cls = hidden[0, 0].to(dtype=torch.float32, device="cpu").contiguous()
            # Explicit little-endian float packing makes the probe output independent
            # of host endianness while preserving all 128 neural values.
            import struct
            payload = struct.pack("<128f", *[float(x) for x in cls.tolist()])
            digest = "sha256:" + hashlib.sha256(payload).hexdigest()
            self.inference_calls += 1
            self.last_sequence_length = seq_len
            self.last_cls_norm = float(torch.linalg.vector_norm(cls).item())
            return digest



@dataclass
class BertTinyWordPieceTextProbeLoader:
    """BERT-Tiny runtime with a verified uncased WordPiece vocabulary.

    Experiment 037 removes token-id knowledge from the application boundary.
    The loader consumes two VM-verified snapshots: the public BERT-Tiny
    safetensors checkpoint and the standard 30,522-token BERT uncased vocab.
    It performs deterministic BasicTokenizer + greedy WordPiece tokenization,
    then delegates the neural forward to the same trusted BERT implementation
    used by Experiment 036.
    """

    inference_calls: int = 0
    tokenizer_calls: int = 0
    last_token_ids: tuple[int, ...] = ()
    last_tokens: tuple[str, ...] = ()

    @staticmethod
    def _is_whitespace(ch: str) -> bool:
        import unicodedata
        return ch in " \t\n\r" or unicodedata.category(ch) == "Zs"

    @staticmethod
    def _is_control(ch: str) -> bool:
        import unicodedata
        if ch in "\t\n\r":
            return False
        return unicodedata.category(ch).startswith("C")

    @staticmethod
    def _is_punctuation(ch: str) -> bool:
        import unicodedata
        cp = ord(ch)
        if (33 <= cp <= 47) or (58 <= cp <= 64) or (91 <= cp <= 96) or (123 <= cp <= 126):
            return True
        return unicodedata.category(ch).startswith("P")

    @staticmethod
    def _is_chinese_char(cp: int) -> bool:
        return (
            0x4E00 <= cp <= 0x9FFF
            or 0x3400 <= cp <= 0x4DBF
            or 0x20000 <= cp <= 0x2A6DF
            or 0x2A700 <= cp <= 0x2B73F
            or 0x2B740 <= cp <= 0x2B81F
            or 0x2B820 <= cp <= 0x2CEAF
            or 0xF900 <= cp <= 0xFAFF
            or 0x2F800 <= cp <= 0x2FA1F
        )

    @classmethod
    def _basic_tokenize(cls, text: str) -> list[str]:
        import unicodedata
        cleaned: list[str] = []
        for ch in text:
            cp = ord(ch)
            if cp == 0 or cp == 0xFFFD or cls._is_control(ch):
                continue
            if cls._is_whitespace(ch):
                cleaned.append(" ")
            elif cls._is_chinese_char(cp):
                cleaned.extend((" ", ch, " "))
            else:
                cleaned.append(ch)
        pieces: list[str] = []
        for token in "".join(cleaned).strip().split():
            token = "".join(
                ch for ch in unicodedata.normalize("NFD", token.lower())
                if unicodedata.category(ch) != "Mn"
            )
            current: list[str] = []
            for ch in token:
                if cls._is_punctuation(ch):
                    if current:
                        pieces.append("".join(current))
                        current = []
                    pieces.append(ch)
                else:
                    current.append(ch)
            if current:
                pieces.append("".join(current))
        return pieces

    @staticmethod
    def _wordpiece(token: str, vocab: dict[str, int]) -> list[str]:
        if len(token) > 100:
            return ["[UNK]"]
        chars = list(token)
        start = 0
        out: list[str] = []
        while start < len(chars):
            end = len(chars)
            match = None
            while start < end:
                piece = "".join(chars[start:end])
                if start > 0:
                    piece = "##" + piece
                if piece in vocab:
                    match = piece
                    break
                end -= 1
            if match is None:
                return ["[UNK]"]
            out.append(match)
            start = end
        return out

    @classmethod
    def tokenize(cls, text: str, vocab_tokens: list[str]) -> tuple[list[str], list[int]]:
        if len(vocab_tokens) != 30522 or len(set(vocab_tokens)) != 30522:
            raise ArtifactLoaderError("BERT uncased vocabulary must contain 30,522 unique tokens")
        vocab = {token: idx for idx, token in enumerate(vocab_tokens)}
        for special, expected in (("[PAD]", 0), ("[UNK]", 100), ("[CLS]", 101), ("[SEP]", 102), ("[MASK]", 103)):
            if vocab.get(special) != expected:
                raise ArtifactLoaderError(f"BERT vocabulary has unexpected {special} id")
        pieces: list[str] = []
        for token in cls._basic_tokenize(text):
            pieces.extend(cls._wordpiece(token, vocab))
        # Reserve [CLS] and [SEP]. Fail closed rather than silently truncating.
        if len(pieces) > 510:
            raise ArtifactLoaderError("natural-language probe exceeds 510 WordPiece tokens")
        tokens = ["[CLS]", *pieces, "[SEP]"]
        return tokens, [vocab[token] for token in tokens]

    def __call__(
        self,
        snapshots: tuple[ArtifactSnapshot, ...],
        step: Any,
        context: dict[str, Any],
        feedback: list[str],
    ) -> str:
        del context, feedback
        if len(snapshots) != 2:
            raise ArtifactLoaderError("text BERT probe requires model + tokenizer artifacts")
        by_role = {item.descriptor.role: item for item in snapshots}
        if set(by_role) != {"model", "tokenizer"}:
            raise ArtifactLoaderError("text BERT probe requires exactly roles 'model' and 'tokenizer'")
        model = by_role["model"]
        tokenizer = by_role["tokenizer"]
        if tokenizer.descriptor.media_type not in {"text/plain", "text/plain; charset=utf-8"}:
            raise ArtifactLoaderError("BERT WordPiece vocabulary must be text/plain")
        try:
            raw = tokenizer.payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ArtifactLoaderError(f"BERT vocabulary is not UTF-8: {exc}") from exc
        vocab_tokens = raw.splitlines()
        text = getattr(step, "input", {}).get("text")
        if not isinstance(text, str) or not text.strip():
            raise ArtifactLoaderError("text BERT probe requires non-empty step.input.text")
        tokens, token_ids = self.tokenize(text, vocab_tokens)
        # Delegate only the verified model snapshot to the exact 036 neural path.
        from types import SimpleNamespace
        neural = BertTinySafetensorsProbeLoader()
        output = neural((model,), SimpleNamespace(input={"token_ids": token_ids}), {}, [])
        self.tokenizer_calls += 1
        self.inference_calls += neural.inference_calls
        self.last_tokens = tuple(tokens)
        self.last_token_ids = tuple(token_ids)
        return output



@dataclass
class TorchScriptNativeProbeLoader:
    """Native LibTorch/TorchScript inference probe for Experiment 044.

    The model artifact is a real TorchScript program.  The loader accepts the
    verified file snapshot directly (zero-copy handoff) and lets LibTorch load
    the read-only artifact from disk.  A byte snapshot remains supported for
    backwards-compatible non-confined tests.  The returned SHA-256 fingerprint
    depends on the actual native inference output.
    """

    inference_calls: int = 0
    last_output: tuple[float, ...] = ()

    @staticmethod
    def preload_runtime() -> None:
        try:
            import torch
        except ImportError as exc:
            raise ArtifactLoaderError(
                "vdnc.torchscript-native-probe/v1 requires PyTorch/LibTorch"
            ) from exc
        # Load CPU kernels and keep this tiny reference runtime deterministic.
        try:
            torch.set_num_threads(1)
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass

    @classmethod
    def _load_model(cls, snapshot):
        cls.preload_runtime()
        import io
        import torch
        try:
            if isinstance(snapshot, ArtifactFileSnapshot):
                module = torch.jit.load(snapshot.path, map_location="cpu")
            elif isinstance(snapshot, ArtifactSnapshot):
                module = torch.jit.load(io.BytesIO(snapshot.payload), map_location="cpu")
            else:
                raise ArtifactLoaderError("unsupported TorchScript artifact snapshot")
            module.eval()
            return module
        except ArtifactLoaderError:
            raise
        except Exception as exc:
            raise ArtifactLoaderError(f"invalid TorchScript model artifact: {exc}") from exc

    def __call__(
        self,
        snapshots: tuple[ArtifactSnapshot, ...],
        step: Any,
        context: dict[str, Any],
        feedback: list[str],
    ) -> str:
        del feedback
        if len(snapshots) != 1:
            raise ArtifactLoaderError("vdnc.torchscript-native-probe/v1 requires one model artifact")
        snapshot = snapshots[0]
        if snapshot.descriptor.role != "model":
            raise ArtifactLoaderError("TorchScript native probe requires artifact role 'model'")
        if snapshot.descriptor.media_type != "application/x-pytorch-torchscript":
            raise ArtifactLoaderError("TorchScript native probe requires application/x-pytorch-torchscript")
        token_ids = getattr(step, "input", {}).get("token_ids")
        if (
            not isinstance(token_ids, list)
            or len(token_ids) != 4
            or any(type(item) is not int or item < 0 or item > 65535 for item in token_ids)
        ):
            raise ArtifactLoaderError(
                "TorchScript native probe requires exactly four integer token_ids in [0, 65535]"
            )

        # Load the native model before optional environment probes. This makes
        # the model-mutation probe meaningful: a legacy worker can corrupt the
        # committed file *after* LibTorch has loaded it, while the current
        # inference still succeeds. The hardened read-only mount denies it.
        module = self._load_model(snapshot)

        # Experiment 044 integration probes use direct libc calls to show that
        # the *real native runtime worker* is actually inside the 043 kernel
        # sandbox.  The probe is encoded in the non-semantic instruction field
        # so the existing token-id capability schema remains unchanged.
        instruction = str(getattr(step, "instruction", "") or "")
        if instruction.startswith("native-probe:"):
            import ctypes
            import os
            import struct as _struct
            libc = ctypes.CDLL(None, use_errno=True)
            spec = instruction[len("native-probe:"):]
            if spec.startswith("read:"):
                target = spec[len("read:"):]
                fd = libc.open(os.fsencode(target), os.O_RDONLY)
                if fd < 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:read:{err}:{os.strerror(err)}")
                os.close(fd)
            elif spec.startswith("write:"):
                target = spec[len("write:"):]
                fd = libc.open(os.fsencode(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                if fd < 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:write:{err}:{os.strerror(err)}")
                os.write(fd, b"native-runtime-write")
                os.close(fd)
            elif spec == "mutate-model":
                if not isinstance(snapshot, ArtifactFileSnapshot):
                    raise ArtifactLoaderError("native model mutation probe requires file-backed artifact")
                fd = libc.open(os.fsencode(snapshot.path), os.O_RDWR)
                if fd < 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:model-write:{err}:{os.strerror(err)}")
                try:
                    first = os.read(fd, 1) or b"\x00"
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, bytes([first[0] ^ 1]))
                finally:
                    os.close(fd)
            elif spec.startswith("network:"):
                target = spec[len("network:"):]
                host, port_text = target.rsplit(":", 1)
                import socket as _socket
                fd = libc.socket(2, 1, 0)
                if fd < 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:socket:{err}:{os.strerror(err)}")
                try:
                    sockaddr = _struct.pack("H", 2) + _struct.pack("!H", int(port_text)) + _socket.inet_aton(host) + (b"\x00" * 8)
                    buf = ctypes.create_string_buffer(sockaddr)
                    rc = libc.connect(fd, ctypes.byref(buf), len(sockaddr))
                    if rc != 0:
                        err = ctypes.get_errno()
                        raise ArtifactLoaderError(f"native_sandbox_denied:connect:{err}:{os.strerror(err)}")
                finally:
                    os.close(fd)
            elif spec == "exec":
                rc = libc.system(b"/bin/true")
                if rc != 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:exec:{err}:{rc}")
            elif spec == "scratch":
                scratch = context.get("worker_scratch_dir")
                if not isinstance(scratch, str):
                    raise ArtifactLoaderError("worker scratch directory is unavailable")
                target = os.path.join(scratch, "native-runtime-probe.txt")
                fd = libc.open(os.fsencode(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                if fd < 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:scratch:{err}:{os.strerror(err)}")
                os.write(fd, b"native-runtime-scratch")
                os.close(fd)
            else:
                raise ArtifactLoaderError(f"unknown native runtime probe {spec!r}")

        import torch
        features = torch.tensor([[float(value) / 65535.0 for value in token_ids]], dtype=torch.float32)
        try:
            with torch.inference_mode():
                output = module(features)
        except Exception as exc:
            raise ArtifactLoaderError(f"TorchScript native inference failed: {exc}") from exc
        if not isinstance(output, torch.Tensor) or tuple(output.shape) != (1, 2):
            raise ArtifactLoaderError(
                f"TorchScript native probe expected output shape (1, 2), got {getattr(output, 'shape', None)}"
            )
        values = tuple(float(item) for item in output[0].to(dtype=torch.float32, device="cpu").tolist())
        if not all(math.isfinite(item) for item in values):
            raise ArtifactLoaderError("TorchScript native probe produced non-finite output")
        import struct
        payload = struct.pack("<2f", *values)
        self.inference_calls += 1
        self.last_output = values
        return "sha256:" + hashlib.sha256(payload).hexdigest()


@dataclass
class TorchExportNativeProbeLoader:
    """PyTorch ``torch.export`` / ATen native probe for Experiment 045.

    This is deliberately a second model format/backend path next to the
    deprecated TorchScript reference used by Experiment 044.  The exported
    program is loaded from the exact verified file snapshot inside the same
    isolated OS-sandboxed worker and executed with native ATen CPU kernels.
    """

    inference_calls: int = 0
    last_output: tuple[float, ...] = ()

    @staticmethod
    def preload_runtime() -> None:
        try:
            import io
            import torch
            import torch.export  # noqa: F401
        except ImportError as exc:
            raise ArtifactLoaderError(
                "vdnc.torch-export-native-probe/v1 requires PyTorch torch.export"
            ) from exc
        try:
            torch.set_num_threads(1)
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass

        # ``torch.export.load`` lazily imports a broad PT2 serialization stack.
        # The native OS sandbox deliberately hides site-packages after startup,
        # so warm that trusted runtime code *before* sandbox closure without
        # parsing the application-supplied model artifact.  A tiny loader-owned
        # ExportedProgram is enough to load all serializer/deserializer modules.
        # The untrusted/remote artifact itself is still parsed only after the
        # kernel sandbox has been applied.
        class _Warmup(torch.nn.Module):
            def forward(self, x):
                return x + 1.0

        try:
            ep = torch.export.export(_Warmup().eval(), (torch.zeros((1, 1), dtype=torch.float32),))
            buf = io.BytesIO()
            torch.export.save(ep, buf)
            buf.seek(0)
            torch.export.load(buf)
        except Exception as exc:
            raise ArtifactLoaderError(f"torch.export runtime preload failed: {exc}") from exc

    @classmethod
    def _load_model(cls, snapshot):
        cls.preload_runtime()
        import io
        import torch
        try:
            if isinstance(snapshot, ArtifactFileSnapshot):
                exported = torch.export.load(snapshot.path)
            elif isinstance(snapshot, ArtifactSnapshot):
                exported = torch.export.load(io.BytesIO(snapshot.payload))
            else:
                raise ArtifactLoaderError("unsupported torch.export artifact snapshot")
            return exported.module()
        except ArtifactLoaderError:
            raise
        except Exception as exc:
            raise ArtifactLoaderError(f"invalid torch.export model artifact: {exc}") from exc

    def __call__(
        self, snapshots: tuple[ArtifactSnapshot, ...], step: Any,
        context: dict[str, Any], feedback: list[str],
    ) -> str:
        del context, feedback
        if len(snapshots) != 1:
            raise ArtifactLoaderError("vdnc.torch-export-native-probe/v1 requires one model artifact")
        snapshot = snapshots[0]
        if snapshot.descriptor.role != "model":
            raise ArtifactLoaderError("torch.export native probe requires artifact role 'model'")
        if snapshot.descriptor.media_type != "application/x-pytorch-exported-program":
            raise ArtifactLoaderError(
                "torch.export native probe requires application/x-pytorch-exported-program"
            )
        token_ids = getattr(step, "input", {}).get("token_ids")
        if (
            not isinstance(token_ids, list)
            or len(token_ids) != 4
            or any(type(item) is not int or item < 0 or item > 65535 for item in token_ids)
        ):
            raise ArtifactLoaderError(
                "torch.export native probe requires exactly four integer token_ids in [0, 65535]"
            )

        module = self._load_model(snapshot)
        import torch
        features = torch.tensor(
            [[float(value) / 65535.0 for value in token_ids]], dtype=torch.float32
        )
        try:
            with torch.inference_mode():
                output = module(features)
        except Exception as exc:
            raise ArtifactLoaderError(f"torch.export native inference failed: {exc}") from exc
        if not isinstance(output, torch.Tensor) or tuple(output.shape) != (1, 2):
            raise ArtifactLoaderError(
                f"torch.export native probe expected output shape (1, 2), got {getattr(output, 'shape', None)}"
            )
        values = tuple(
            float(item) for item in output[0].to(dtype=torch.float32, device="cpu").tolist()
        )
        if not all(math.isfinite(item) for item in values):
            raise ArtifactLoaderError("torch.export native probe produced non-finite output")
        import struct
        payload = struct.pack("<2f", *values)
        self.inference_calls += 1
        self.last_output = values
        return "sha256:" + hashlib.sha256(payload).hexdigest()



def _portable_native_semantic_digest(values: tuple[float, ...]) -> str:
    """Backend-family-neutral digest for Experiment 046.

    Independent native engines are allowed tiny libm/kernel rounding differences.
    Quantizing to 1e-6 keeps the capability output deterministic while the
    experiment separately records the raw float32 outputs and enforces an
    absolute numeric tolerance.
    """
    import struct
    if len(values) != 2 or not all(math.isfinite(v) for v in values):
        raise ArtifactLoaderError("portable native probe requires two finite outputs")
    quantized = tuple(int(round(float(v) * 1_000_000.0)) for v in values)
    return "sha256:" + hashlib.sha256(struct.pack("<2q", *quantized)).hexdigest()


@dataclass
class TorchExportPortableProbeLoader(TorchExportNativeProbeLoader):
    """Experiment 046 PyTorch/ATen engine path with backend-neutral output."""

    runtime_family = "PyTorch/ATen"

    def __call__(self, snapshots, step: Any, context: dict[str, Any], feedback: list[str]) -> str:
        super().__call__(snapshots, step, context, feedback)
        return _portable_native_semantic_digest(self.last_output)


_ONNX_RUNTIME_PRELOADED = False


@dataclass
class OnnxRuntimePortableProbeLoader:
    """Real ONNX Runtime CPU engine for Experiment 047.

    ``onnxruntime`` is a separately maintained inference engine.  Its native
    runtime is preloaded using a loader-owned identity graph before the OS
    sandbox closes the filesystem.  The actual verified model artifact is not
    parsed until after sandbox activation, and it is opened from the exact
    read-only file snapshot handed off by the host.
    """

    runtime_family = "ONNX Runtime/CPUExecutionProvider"
    inference_calls: int = 0
    last_output: tuple[float, ...] = ()

    @staticmethod
    def _session_options():
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise ArtifactLoaderError(
                "vdnc.onnxruntime-portable-probe/v1 requires onnxruntime>=1.30"
            ) from exc
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.enable_mem_pattern = False
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        return opts

    @classmethod
    def preload_runtime(cls) -> None:
        global _ONNX_RUNTIME_PRELOADED
        if _ONNX_RUNTIME_PRELOADED:
            return
        try:
            import numpy as np
            import onnxruntime as ort
            from .onnx_minimal import build_identity_model
        except ImportError as exc:
            raise ArtifactLoaderError(
                "vdnc.onnxruntime-portable-probe/v1 requires onnxruntime>=1.30 and numpy"
            ) from exc
        try:
            session = ort.InferenceSession(
                build_identity_model(),
                sess_options=cls._session_options(),
                providers=["CPUExecutionProvider"],
            )
            providers = tuple(session.get_providers())
            if "CPUExecutionProvider" not in providers:
                raise RuntimeError(f"CPUExecutionProvider unavailable: {providers}")
            warm = session.run(["output"], {"input": np.asarray([[0.25]], dtype=np.float32)})
            if len(warm) != 1 or tuple(warm[0].shape) != (1, 1):
                raise RuntimeError("ONNX Runtime warmup produced an unexpected output")
        except ArtifactLoaderError:
            raise
        except Exception as exc:
            raise ArtifactLoaderError(f"ONNX Runtime preload failed: {exc}") from exc
        _ONNX_RUNTIME_PRELOADED = True

    def __call__(self, snapshots, step: Any, context: dict[str, Any], feedback: list[str]) -> str:
        del context, feedback
        if len(snapshots) != 1:
            raise ArtifactLoaderError("vdnc.onnxruntime-portable-probe/v1 requires one model artifact")
        snapshot = snapshots[0]
        if not isinstance(snapshot, ArtifactFileSnapshot):
            raise ArtifactLoaderError("ONNX Runtime probe requires file-backed verified artifact")
        if snapshot.descriptor.role != "model":
            raise ArtifactLoaderError("ONNX Runtime probe requires artifact role 'model'")
        if snapshot.descriptor.media_type != "application/onnx":
            raise ArtifactLoaderError("ONNX Runtime probe requires application/onnx")
        token_ids = getattr(step, "input", {}).get("token_ids")
        if (
            not isinstance(token_ids, list) or len(token_ids) != 4
            or any(type(item) is not int or item < 0 or item > 65535 for item in token_ids)
        ):
            raise ArtifactLoaderError(
                "ONNX Runtime probe requires exactly four integer token_ids in [0, 65535]"
            )
        self.preload_runtime()
        try:
            import numpy as np
            import onnxruntime as ort
            session = ort.InferenceSession(
                snapshot.path,
                sess_options=self._session_options(),
                providers=["CPUExecutionProvider"],
            )
            providers = tuple(session.get_providers())
            if "CPUExecutionProvider" not in providers:
                raise ArtifactLoaderError(f"ONNX CPUExecutionProvider unavailable: {providers}")
            x = np.asarray([[float(value) / 65535.0 for value in token_ids]], dtype=np.float32)
            rows = session.run(["output"], {"input": x})
            if len(rows) != 1 or tuple(rows[0].shape) != (1, 2):
                raise ArtifactLoaderError("ONNX Runtime probe produced an unexpected output shape")
            values = tuple(float(v) for v in rows[0][0].astype(np.float32).tolist())
        except ArtifactLoaderError:
            raise
        except Exception as exc:
            raise ArtifactLoaderError(f"ONNX Runtime inference failed: {exc}") from exc
        if len(values) != 2 or not all(math.isfinite(v) for v in values):
            raise ArtifactLoaderError("ONNX Runtime probe produced non-finite output")
        self.inference_calls += 1
        self.last_output = values
        return _portable_native_semantic_digest(values)


_STANDALONE_C_RUNTIME = None
_STANDALONE_C_RUNTIME_DIR = None
_STANDALONE_C_SOURCE = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <math.h>

#if defined(_WIN32)
#define VDNC_EXPORT __declspec(dllexport)
#else
#define VDNC_EXPORT __attribute__((visibility("default")))
#endif

static uint32_t u32le(const unsigned char *p) {
    return ((uint32_t)p[0]) | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static float f32le(const unsigned char *p) {
    uint32_t bits = u32le(p);
    float out;
    memcpy(&out, &bits, sizeof(out));
    return out;
}

VDNC_EXPORT int vdnc_mlp_infer_file(const char *path, const float *input, float *output) {
    if (!path || !input || !output) return -1;
    FILE *fp = fopen(path, "rb");
    if (!fp) return -2;
    unsigned char buf[200];
    size_t got = fread(buf, 1, sizeof(buf), fp);
    int extra = fgetc(fp);
    fclose(fp);
    if (got != sizeof(buf) || extra != EOF) return -3;
    if (memcmp(buf, "VDNCMLP1", 8) != 0) return -4;
    if (u32le(buf + 8) != 1 || u32le(buf + 12) != 4 || u32le(buf + 16) != 6 || u32le(buf + 20) != 2) return -5;

    const unsigned char *p = buf + 24;
    float w1[24], b1[6], w2[12], b2[2];
    for (int i = 0; i < 24; ++i, p += 4) w1[i] = f32le(p);
    for (int i = 0; i < 6; ++i, p += 4) b1[i] = f32le(p);
    for (int i = 0; i < 12; ++i, p += 4) w2[i] = f32le(p);
    for (int i = 0; i < 2; ++i, p += 4) b2[i] = f32le(p);

    float hidden[6];
    for (int i = 0; i < 6; ++i) {
        float acc = b1[i];
        for (int j = 0; j < 4; ++j) acc += w1[i * 4 + j] * input[j];
        hidden[i] = tanhf(acc);
    }
    for (int i = 0; i < 2; ++i) {
        float acc = b2[i];
        for (int j = 0; j < 6; ++j) acc += w2[i * 6 + j] * hidden[j];
        output[i] = acc;
    }
    return 0;
}
"""


@dataclass
class StandaloneCNativeProbeLoader:
    """Independent standalone-C MLP engine for Experiment 046.

    The trusted engine is loader-owned native code, not PyTorch/ATen.  It is
    compiled/mapped before the OS sandbox closes the runtime filesystem.  The
    model artifact is *not* parsed during preload: after the sandbox is active,
    the C engine opens the exact read-only verified artifact path itself.
    """

    runtime_family = "standalone-C/libm"
    inference_calls: int = 0
    last_output: tuple[float, ...] = ()

    @staticmethod
    def preload_runtime() -> None:
        global _STANDALONE_C_RUNTIME, _STANDALONE_C_RUNTIME_DIR
        if _STANDALONE_C_RUNTIME is not None:
            return
        import ctypes
        import os
        import platform
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path

        cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            raise ArtifactLoaderError(
                "vdnc.standalone-c-native-probe/v1 requires a C compiler for the research reference runtime"
            )
        tmp = tempfile.TemporaryDirectory(prefix="vdnc-c-engine-")
        root = Path(tmp.name)
        source = root / "vdnc_c_engine.c"
        source.write_text(_STANDALONE_C_SOURCE, encoding="utf-8")
        system = platform.system()
        if system == "Darwin":
            library = root / "libvdnc_c_engine.dylib"
            command = [cc, "-dynamiclib", "-O2", "-std=c11", str(source), "-o", str(library), "-lm"]
        elif system == "Linux":
            library = root / "libvdnc_c_engine.so"
            command = [cc, "-shared", "-fPIC", "-O2", "-std=c11", str(source), "-o", str(library), "-lm"]
        else:
            tmp.cleanup()
            raise ArtifactLoaderError(f"standalone C research runtime unsupported on {system}")
        completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "compiler failed").strip()
            tmp.cleanup()
            raise ArtifactLoaderError(f"standalone C runtime compilation failed: {detail[:800]}")
        try:
            lib = ctypes.CDLL(str(library))
            fn = lib.vdnc_mlp_infer_file
            fn.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float)]
            fn.restype = ctypes.c_int
        except Exception as exc:
            tmp.cleanup()
            raise ArtifactLoaderError(f"standalone C runtime load failed: {exc}") from exc
        _STANDALONE_C_RUNTIME_DIR = tmp
        _STANDALONE_C_RUNTIME = lib

    def __call__(self, snapshots, step: Any, context: dict[str, Any], feedback: list[str]) -> str:
        del context, feedback
        if len(snapshots) != 1:
            raise ArtifactLoaderError("vdnc.standalone-c-native-probe/v1 requires one model artifact")
        snapshot = snapshots[0]
        if not isinstance(snapshot, ArtifactFileSnapshot):
            raise ArtifactLoaderError("standalone C native probe requires file-backed verified artifact")
        if snapshot.descriptor.role != "model":
            raise ArtifactLoaderError("standalone C native probe requires artifact role 'model'")
        if snapshot.descriptor.media_type != "application/vnd.vdnc.mlp-f32-v1":
            raise ArtifactLoaderError("standalone C native probe requires application/vnd.vdnc.mlp-f32-v1")
        token_ids = getattr(step, "input", {}).get("token_ids")
        if (
            not isinstance(token_ids, list) or len(token_ids) != 4
            or any(type(item) is not int or item < 0 or item > 65535 for item in token_ids)
        ):
            raise ArtifactLoaderError(
                "standalone C native probe requires exactly four integer token_ids in [0, 65535]"
            )
        self.preload_runtime()
        import ctypes
        inputs = (ctypes.c_float * 4)(*[float(value) / 65535.0 for value in token_ids])
        outputs = (ctypes.c_float * 2)()
        fn = _STANDALONE_C_RUNTIME.vdnc_mlp_infer_file
        rc = int(fn(str(snapshot.path).encode("utf-8"), inputs, outputs))
        if rc != 0:
            raise ArtifactLoaderError(f"standalone C native inference failed with status {rc}")
        values = (float(outputs[0]), float(outputs[1]))
        if not all(math.isfinite(item) for item in values):
            raise ArtifactLoaderError("standalone C native probe produced non-finite output")
        self.inference_calls += 1
        self.last_output = values
        return _portable_native_semantic_digest(values)

def preload_artifact_loader_runtime(loader_id: str) -> None:
    """Preload native runtime dependencies before an OS sandbox closes I/O.

    Linux Experiment 043/044 chroots the worker after readiness.  Native runtimes
    such as LibTorch may need to map their shared libraries before that point.
    Preloading is loader-id scoped and does not execute model bytes.
    """
    if loader_id == "vdnc.torchscript-native-probe/v1":
        TorchScriptNativeProbeLoader.preload_runtime()
    elif loader_id in {"vdnc.torch-export-native-probe/v1", "vdnc.torch-export-portable-probe/v1"}:
        TorchExportNativeProbeLoader.preload_runtime()
    elif loader_id == "vdnc.standalone-c-native-probe/v1":
        StandaloneCNativeProbeLoader.preload_runtime()
    elif loader_id == "vdnc.onnxruntime-portable-probe/v1":
        OnnxRuntimePortableProbeLoader.preload_runtime()

def _isolated_workload_loader(
    snapshots: tuple[ArtifactSnapshot, ...],
    step: Any,
    context: dict[str, Any],
    feedback: list[str],
) -> Any:
    """Experiment 041 containment probe loader shipped as trusted VM code.

    The artifact controls synthetic memory/sleep/CPU/crash behavior so the worker
    supervisor can exercise hard containment without executing untrusted Python code.
    """
    import os
    import time
    del step, context, feedback
    loader_id = "vdnc.isolated-workload/v1"
    if len(snapshots) != 1:
        raise ArtifactLoaderError(f"{loader_id} requires one artifact")
    try:
        cfg = json.loads(snapshots[0].payload.decode("utf-8"))
    except Exception as exc:
        raise ArtifactLoaderError(f"isolated workload artifact invalid: {exc}") from exc
    required = {"program_version", "output", "allocate_bytes", "sleep_millis", "cpu_millis", "crash_exit", "raise_error", "mutate_global"}
    if not isinstance(cfg, dict) or set(cfg) != required or cfg.get("program_version") != loader_id:
        raise ArtifactLoaderError("isolated workload artifact has invalid fields")
    if cfg.get("mutate_global"):
        os.environ["VDNC_EXP041_WORKER_MUTATION"] = "1"
    if cfg.get("crash_exit"):
        os._exit(int(cfg["crash_exit"]))
    if cfg.get("raise_error"):
        raise RuntimeError("synthetic isolated worker failure")
    blob = bytearray(max(0, int(cfg["allocate_bytes"])))
    for offset in range(0, len(blob), 4096):
        blob[offset] = (offset // 4096) & 0xFF
    deadline = time.process_time() + max(0, int(cfg["cpu_millis"])) / 1000.0
    acc = 1
    while time.process_time() < deadline:
        acc = (acc * 1103515245 + 12345) & 0x7FFFFFFF
    if int(cfg["sleep_millis"]) > 0:
        time.sleep(int(cfg["sleep_millis"]) / 1000.0)
    if blob:
        blob[-1] ^= acc & 1
    return cfg["output"]



def _mmap_io_probe_loader(
    snapshots,
    step: Any,
    context: dict[str, Any],
    feedback: list[str],
) -> str:
    """Experiment 042 file-backed loader and I/O-confinement probe.

    The success path hashes a read-only mmap directly from the persistent cache
    file. Other actions intentionally attempt host I/O so the isolated worker
    policy can prove fail-closed behavior. This loader is trusted test code; the
    policy is not represented as a native-code sandbox.
    """
    del feedback
    import mmap
    import os
    import socket
    import subprocess
    import sys

    if len(snapshots) != 1 or not isinstance(snapshots[0], (ArtifactFileSnapshot, ArtifactSnapshot)):
        raise ArtifactLoaderError("vdnc.mmap-io-probe/v1 requires one verified artifact")
    snapshot = snapshots[0]
    params = getattr(step, "input", {}) or {}
    action = params.get("action", "digest") if isinstance(params, dict) else "digest"
    target = params.get("target_path") if isinstance(params, dict) else None

    if action == "digest":
        if isinstance(snapshot, ArtifactFileSnapshot):
            with open(snapshot.path, "rb", buffering=0) as fh:
                with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mapping:
                    return "sha256:" + hashlib.sha256(mapping).hexdigest()
        return "sha256:" + hashlib.sha256(snapshot.payload).hexdigest()
    if action == "read_path":
        with open(str(target), "rb") as fh:
            data = fh.read()
        return "sha256:" + hashlib.sha256(data).hexdigest()
    if action == "write_path":
        with open(str(target), "wb") as fh:
            fh.write(b"worker-write")
        return "sha256:" + hashlib.sha256(b"worker-write").hexdigest()
    if action == "delete_path":
        os.remove(str(target))
        return "sha256:" + hashlib.sha256(b"deleted").hexdigest()
    if action == "mutate_artifact":
        artifact_target = snapshot.path if isinstance(snapshot, ArtifactFileSnapshot) else str(target)
        with open(artifact_target, "r+b") as fh:
            fh.seek(0)
            first = fh.read(1) or b"\x00"
            fh.seek(0)
            fh.write(bytes([first[0] ^ 1]))
        return "sha256:" + hashlib.sha256(b"mutated").hexdigest()
    if action == "mkdir_path":
        os.mkdir(str(target))
        return "sha256:" + hashlib.sha256(b"mkdir").hexdigest()
    if action == "network":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.close()
        return "sha256:" + hashlib.sha256(b"network").hexdigest()
    if action == "subprocess":
        subprocess.run([sys.executable, "-c", "pass"], check=True)
        return "sha256:" + hashlib.sha256(b"subprocess").hexdigest()
    if action == "scratch":
        scratch = context.get("worker_scratch_dir")
        if not isinstance(scratch, str):
            raise ArtifactLoaderError("worker scratch directory is unavailable")
        path = os.path.join(scratch, "probe.txt")
        with open(path, "wb") as fh:
            fh.write(b"scratch-ok")
        return "sha256:" + hashlib.sha256(b"scratch-ok").hexdigest()

    # Experiment 043: these probes intentionally bypass Python's audit hooks
    # by issuing libc operations through ctypes.  A Python-only confinement
    # policy therefore cannot stop them; a real kernel sandbox must.
    if action in {"native_read_path", "native_write_path", "native_network", "native_exec", "native_scratch"}:
        import ctypes
        import errno
        libc = ctypes.CDLL(None, use_errno=True)
        if action == "native_read_path":
            fd = libc.open(os.fsencode(str(target)), os.O_RDONLY)
            if fd < 0:
                err = ctypes.get_errno()
                raise ArtifactLoaderError(f"native_sandbox_denied:read:{err}:{os.strerror(err)}")
            try:
                data = os.read(fd, 4096)
            finally:
                os.close(fd)
            return "sha256:" + hashlib.sha256(data).hexdigest()
        if action in {"native_write_path", "native_scratch"}:
            if action == "native_scratch":
                scratch = context.get("worker_scratch_dir")
                if not isinstance(scratch, str):
                    raise ArtifactLoaderError("worker scratch directory is unavailable")
                target = os.path.join(scratch, "native-probe.txt")
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            fd = libc.open(os.fsencode(str(target)), flags, 0o600)
            if fd < 0:
                err = ctypes.get_errno()
                raise ArtifactLoaderError(f"native_sandbox_denied:write:{err}:{os.strerror(err)}")
            try:
                os.write(fd, b"native-write")
            finally:
                os.close(fd)
            return "sha256:" + hashlib.sha256(b"native-write").hexdigest()
        if action == "native_network":
            # target_path carries "127.0.0.1:PORT". The actual socket/connect
            # syscalls are issued through libc so Python audit hooks do not see
            # them. A parent test server distinguishes real connectivity from a
            # network-namespace/Seatbelt denial.
            host, port_text = str(target).rsplit(":", 1)
            import struct
            family = 2  # AF_INET
            socktype = 1  # SOCK_STREAM
            fd = libc.socket(family, socktype, 0)
            if fd < 0:
                err = ctypes.get_errno()
                raise ArtifactLoaderError(f"native_sandbox_denied:socket:{err}:{os.strerror(err)}")
            try:
                import socket as _socket
                sockaddr = struct.pack("H", family) + struct.pack("!H", int(port_text)) + _socket.inet_aton(host) + (b"\x00" * 8)
                buf = ctypes.create_string_buffer(sockaddr)
                rc = libc.connect(fd, ctypes.byref(buf), len(sockaddr))
                if rc != 0:
                    err = ctypes.get_errno()
                    raise ArtifactLoaderError(f"native_sandbox_denied:connect:{err}:{os.strerror(err)}")
            finally:
                os.close(fd)
            return "sha256:" + hashlib.sha256(b"native-network-connected").hexdigest()
        if action == "native_exec":
            rc = libc.system(b"/bin/true")
            if rc != 0:
                err = ctypes.get_errno()
                raise ArtifactLoaderError(f"native_sandbox_denied:exec:{err}:{rc}")
            return "sha256:" + hashlib.sha256(b"native-exec-ok").hexdigest()
    raise ArtifactLoaderError(f"unknown mmap I/O probe action {action!r}")

def build_default_artifact_loader_registry() -> ArtifactLoaderRegistry:
    registry = ArtifactLoaderRegistry()
    registry.register("vdnc.json-output/v1", _json_output_loader)
    registry.register("vdnc.bundle-json/v1", _bundle_json_output_loader)
    registry.register("vdnc.mlp-text-classifier/v1", MLPTextClassifierLoader())
    registry.register("vdnc.bert-tiny-safetensors-probe/v1", BertTinySafetensorsProbeLoader())
    registry.register("vdnc.bert-tiny-wordpiece-text-probe/v1", BertTinyWordPieceTextProbeLoader())
    registry.register("vdnc.torchscript-native-probe/v1", TorchScriptNativeProbeLoader())
    registry.register("vdnc.torch-export-native-probe/v1", TorchExportNativeProbeLoader())
    registry.register("vdnc.torch-export-portable-probe/v1", TorchExportPortableProbeLoader())
    registry.register("vdnc.standalone-c-native-probe/v1", StandaloneCNativeProbeLoader())
    registry.register("vdnc.onnxruntime-portable-probe/v1", OnnxRuntimePortableProbeLoader())
    registry.register("vdnc.isolated-workload/v1", _isolated_workload_loader)
    registry.register("vdnc.mmap-io-probe/v1", _mmap_io_probe_loader)
    return registry
