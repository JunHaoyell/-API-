from __future__ import annotations

import os
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Iterable

from .acquisition import (
    ArtifactAcquisitionError,
    ArtifactAcquisitionIntegrityError,
    ArtifactAcquisitionInterruptedError,
    ArtifactChunkPlan,
    ArtifactSourceUnavailableError,
    VerifiedArtifactAcquirer,
)
from .artifacts import ArtifactDescriptor, ArtifactIntegrityError, ArtifactSnapshot


class ArtifactHttpProtocolError(ArtifactAcquisitionIntegrityError):
    """HTTP transport metadata is inconsistent with the requested artifact/range."""


_CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)


def _verified_https_context() -> ssl.SSLContext:
    """Build a verified TLS context without disabling certificate checks.

    Python.org macOS installers can have an uninitialized OpenSSL CA path until
    ``Install Certificates.command`` has been run.  We keep the platform trust
    store and, when available, augment it with certifi's Mozilla CA bundle.
    ``VDNC_CA_BUNDLE`` may point at an operator-managed CA bundle (for example
    an enterprise TLS inspection root) without weakening hostname verification.
    """
    context = ssl.create_default_context()
    override = os.environ.get("VDNC_CA_BUNDLE")
    if override:
        try:
            context.load_verify_locations(cafile=override)
        except (OSError, ssl.SSLError) as exc:
            raise ArtifactSourceUnavailableError(
                f"VDNC_CA_BUNDLE could not be loaded from {override!r}: {exc}"
            ) from exc
        return context
    try:
        import certifi  # type: ignore
    except ImportError:
        return context
    try:
        context.load_verify_locations(cafile=certifi.where())
    except (OSError, ssl.SSLError) as exc:
        raise ArtifactSourceUnavailableError(
            f"certifi CA bundle could not be loaded: {exc}"
        ) from exc
    return context


def _strong_etag(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value or value.startswith("W/"):
        return None
    return value


@dataclass(frozen=True)
class HttpRangeResponse:
    status: int
    requested_offset: int
    final_url: str
    etag: str | None
    content_range: str | None
    content_length: int | None
    content_encoding: str | None
    expected_body_bytes: int
    body: Iterable[bytes]


@dataclass
class HttpArtifactSourceRegistry:
    """Untrusted HTTP locations with strict Range-response validation.

    URLs and ETags are transport metadata, not execution authority.  The bound
    ArtifactDescriptor and chunk plan remain the content-identity roots.
    """

    urls: dict[str, str] = field(default_factory=dict)
    timeout: float = 5.0
    read_size: int = 64 * 1024
    open_calls: int = 0
    requested_offsets: list[int] = field(default_factory=list)
    requested_if_ranges: list[str | None] = field(default_factory=list)
    statuses: list[int] = field(default_factory=list)
    final_urls: list[str] = field(default_factory=list)

    # Compatibility with CapabilityRegistry/VerifiedArtifactAcquirer.has_source.
    @property
    def sources(self) -> dict[str, str]:
        return self.urls

    def register_url(self, source_id: str, url: str) -> None:
        if not isinstance(source_id, str) or not source_id.strip():
            raise ArtifactSourceUnavailableError("source_id must be a non-empty string")
        if source_id in self.urls:
            raise ArtifactSourceUnavailableError(f"artifact source {source_id!r} is already registered")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ArtifactSourceUnavailableError("HTTP artifact URL must use http or https")
        self.urls[source_id] = url

    def supports_range(self, source_id: str) -> bool:
        return source_id in self.urls

    def open_http_from(
        self,
        source_id: str,
        offset: int,
        *,
        expected_size: int,
        if_range_etag: str | None = None,
    ) -> HttpRangeResponse:
        try:
            url = self.urls[source_id]
        except KeyError as exc:
            raise ArtifactSourceUnavailableError(f"artifact source {source_id!r} is not configured") from exc
        if type(offset) is not int or offset < 0 or offset > expected_size:
            raise ArtifactHttpProtocolError("HTTP range offset is outside expected artifact size")

        headers = {"Accept-Encoding": "identity", "User-Agent": "vdnc-vm-exp030/1"}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
            if if_range_etag is not None:
                headers["If-Range"] = if_range_etag

        self.open_calls += 1
        self.requested_offsets.append(offset)
        self.requested_if_ranges.append(if_range_etag)
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            if url.startswith("https://"):
                response = urllib.request.urlopen(
                    request, timeout=self.timeout, context=_verified_https_context()
                )
            else:
                response = urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            raise ArtifactHttpProtocolError(f"HTTP artifact request failed with status {exc.code}") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise ArtifactSourceUnavailableError(
                    "HTTPS certificate verification failed. VDNC does not disable TLS verification. "
                    "Install/refresh certifi (python3 -m pip install -U certifi), run the "
                    "Python.org macOS 'Install Certificates.command', or set VDNC_CA_BUNDLE "
                    "to a trusted operator CA bundle if your network uses TLS inspection. "
                    f"Original error: {reason}"
                ) from exc
            raise ArtifactSourceUnavailableError(f"HTTP artifact source could not be opened: {exc}") from exc
        except Exception as exc:
            raise ArtifactSourceUnavailableError(f"HTTP artifact source could not be opened: {exc}") from exc

        status = int(getattr(response, "status", response.getcode()))
        final_url = response.geturl()
        self.statuses.append(status)
        self.final_urls.append(final_url)
        h = response.headers
        etag = h.get("ETag")
        content_range = h.get("Content-Range")
        content_encoding = h.get("Content-Encoding")
        raw_length = h.get("Content-Length")
        try:
            content_length = None if raw_length is None else int(raw_length)
        except ValueError as exc:
            response.close()
            raise ArtifactHttpProtocolError("HTTP Content-Length is not an integer") from exc

        if content_encoding is not None and content_encoding.strip().lower() not in {"", "identity"}:
            response.close()
            raise ArtifactHttpProtocolError(
                f"HTTP content encoding {content_encoding!r} is incompatible with byte-range identity"
            )

        if offset > 0 and status != 206:
            response.close()
            raise ArtifactHttpProtocolError(
                f"resumed HTTP acquisition requires 206 Partial Content, got {status}"
            )
        if offset == 0 and status not in {200, 206}:
            response.close()
            raise ArtifactHttpProtocolError(f"initial HTTP acquisition requires 200 or 206, got {status}")

        if status == 206:
            if content_range is None:
                response.close()
                raise ArtifactHttpProtocolError("206 response is missing Content-Range")
            match = _CONTENT_RANGE_RE.fullmatch(content_range.strip())
            if match is None:
                response.close()
                raise ArtifactHttpProtocolError("HTTP Content-Range is malformed")
            start, end, total_text = match.groups()
            start_i, end_i = int(start), int(end)
            if total_text == "*":
                response.close()
                raise ArtifactHttpProtocolError("HTTP Content-Range total must be explicit")
            total_i = int(total_text)
            if start_i != offset:
                response.close()
                raise ArtifactHttpProtocolError(
                    f"HTTP Content-Range starts at {start_i}, expected {offset}"
                )
            if total_i != expected_size:
                response.close()
                raise ArtifactHttpProtocolError(
                    f"HTTP Content-Range total is {total_i}, expected {expected_size}"
                )
            if end_i < start_i or end_i >= total_i:
                response.close()
                raise ArtifactHttpProtocolError("HTTP Content-Range end is invalid")
            expected_body = end_i - start_i + 1
            if content_length is not None and content_length != expected_body:
                response.close()
                raise ArtifactHttpProtocolError(
                    f"HTTP Content-Length {content_length} disagrees with range span {expected_body}"
                )
        else:
            expected_body = expected_size
            if content_range is not None:
                response.close()
                raise ArtifactHttpProtocolError("200 response must not carry resumable Content-Range")
            if content_length is not None and content_length != expected_size:
                response.close()
                raise ArtifactHttpProtocolError(
                    f"HTTP full-response Content-Length {content_length} != expected {expected_size}"
                )

        prior = _strong_etag(if_range_etag)
        current = _strong_etag(etag)
        if prior is not None and (current is None or current != prior):
            response.close()
            raise ArtifactHttpProtocolError("strong ETag continuity failed during resume")

        def body_iter():
            received = 0
            try:
                while True:
                    chunk = response.read(self.read_size)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > expected_body:
                        raise ArtifactHttpProtocolError("HTTP response body exceeded advertised byte range")
                    yield bytes(chunk)
            except ArtifactAcquisitionError:
                raise
            except Exception as exc:
                raise ArtifactAcquisitionInterruptedError(f"HTTP artifact body read was interrupted: {exc}") from exc
            finally:
                response.close()
            if received != expected_body:
                raise ArtifactAcquisitionInterruptedError(
                    f"HTTP artifact body ended after {received} bytes; expected {expected_body}"
                )

        return HttpRangeResponse(
            status=status,
            requested_offset=offset,
            final_url=final_url,
            etag=etag,
            content_range=content_range,
            content_length=content_length,
            content_encoding=content_encoding,
            expected_body_bytes=expected_body,
            body=body_iter(),
        )


@dataclass
class VerifiedHttpArtifactAcquirer(VerifiedArtifactAcquirer):
    """Experiment-030 acquirer enforcing HTTP metadata before chunk publication."""

    sources: HttpArtifactSourceRegistry
    http_protocol_failures: int = 0
    etag_continuity_checks: int = 0

    def bind(self, descriptor: ArtifactDescriptor, source_id: str) -> None:
        if source_id not in self.sources.urls:
            raise ArtifactSourceUnavailableError(f"cannot bind unknown artifact source {source_id!r}")
        self.locations[self.location_key(descriptor)] = source_id

    def bind_resumable(
        self, descriptor: ArtifactDescriptor, source_id: str, plan: ArtifactChunkPlan
    ) -> None:
        plan.assert_descriptor(descriptor)
        self.bind(descriptor, source_id)
        self.chunk_plans[self.location_key(descriptor)] = plan

    def _resume_transport_metadata(self, key: str) -> dict[str, str]:
        getter = getattr(self.store, "resume_transport_metadata", None)
        if getter is None:
            return {}
        value = getter(key)
        return {} if value is None else dict(value)

    def _set_resume_transport_metadata(self, key: str, metadata: dict[str, str]) -> None:
        setter = getattr(self.store, "set_resume_transport_metadata", None)
        if setter is not None:
            setter(key, metadata)

    def _clear_resume(self, key: str) -> None:
        self.store.clear_resume(key)
        self.resume_resets += 1

    def _acquire_atomic_stream(self, descriptor: ArtifactDescriptor, source_id: str) -> ArtifactSnapshot:
        # HTTP initial fetch is still staged and whole-artifact verified.  A 200
        # response is legal only from byte zero.
        self.acquisition_calls += 1
        token = self.store.begin_staging(descriptor)
        committed = False
        try:
            try:
                response = self.sources.open_http_from(source_id, 0, expected_size=descriptor.size_bytes)
                for chunk in response.body:
                    self.store.append_staging(token, chunk)
                    self.chunks_received += 1
                    self.bytes_received += len(chunk)
            except ArtifactHttpProtocolError:
                self.http_protocol_failures += 1
                raise
            try:
                self.store.commit_staging(token, descriptor)
            except ArtifactIntegrityError as exc:
                raise ArtifactAcquisitionIntegrityError(str(exc)) from exc
            committed = True
            self.commits += 1
            return self.store.snapshot(descriptor)
        finally:
            if not committed and self.store.has_staging(token):
                self.store.abort_staging(token)
                self.aborts += 1

    def _acquire_resumable(
        self, descriptor: ArtifactDescriptor, source_id: str, plan: ArtifactChunkPlan
    ) -> ArtifactSnapshot:
        plan.assert_descriptor(descriptor)
        self.acquisition_calls += 1
        resume_key = self.store.begin_resume(descriptor, plan.digest)
        stored = self.store.resume_chunks_snapshot(resume_key)
        try:
            for index, chunk in enumerate(stored):
                plan.verify_chunk(index, chunk)
        except Exception as exc:
            from .acquisition import ArtifactChunkPlanError
            if isinstance(exc, (ArtifactAcquisitionIntegrityError, ArtifactChunkPlanError)):
                self._clear_resume(resume_key)
                resume_key = self.store.begin_resume(descriptor, plan.digest)
                stored = ()
            else:
                raise

        if len(stored) > len(plan.chunk_sha256):
            self._clear_resume(resume_key)
            raise ArtifactAcquisitionIntegrityError("resume checkpoint contains too many chunks")

        reused = len(stored)
        if reused:
            self.resumed_acquisitions += 1
            self.reused_verified_chunks += reused
        offset = sum(len(chunk) for chunk in stored)
        next_index = reused
        buffer = bytearray()
        transport = self._resume_transport_metadata(resume_key)
        prior_etag = _strong_etag(transport.get("strong_etag"))
        if prior_etag is not None and offset > 0:
            self.etag_continuity_checks += 1

        try:
            response = self.sources.open_http_from(
                source_id, offset, expected_size=descriptor.size_bytes,
                if_range_etag=prior_etag if offset > 0 else None,
            )
            current_etag = _strong_etag(response.etag)
            if current_etag is not None:
                self._set_resume_transport_metadata(resume_key, {"strong_etag": current_etag})
            for piece in response.body:
                self.chunks_received += 1
                self.bytes_received += len(piece)
                buffer.extend(piece)
                while next_index < len(plan.chunk_sha256):
                    needed = plan.expected_chunk_size(next_index)
                    if len(buffer) < needed:
                        break
                    chunk = bytes(buffer[:needed]); del buffer[:needed]
                    plan.verify_chunk(next_index, chunk)
                    self.store.append_resume_chunk(resume_key, chunk)
                    self.verified_chunks += 1
                    next_index += 1
                if next_index == len(plan.chunk_sha256) and buffer:
                    self._clear_resume(resume_key)
                    raise ArtifactAcquisitionIntegrityError("HTTP resume exceeded expected artifact size")
        except ArtifactHttpProtocolError:
            self.http_protocol_failures += 1
            self._clear_resume(resume_key)
            raise
        except ArtifactAcquisitionIntegrityError:
            self._clear_resume(resume_key)
            raise
        except ArtifactAcquisitionError:
            raise
        except Exception as exc:
            raise ArtifactAcquisitionInterruptedError(f"HTTP resumable acquisition interrupted: {exc}") from exc

        if next_index != len(plan.chunk_sha256) or buffer:
            raise ArtifactAcquisitionInterruptedError(
                f"artifact {descriptor.artifact_id!r} acquisition ended before all chunks verified"
            )

        assembled = b"".join(self.store.resume_chunks_snapshot(resume_key))
        try:
            descriptor.verify(assembled)
        except ArtifactIntegrityError as exc:
            self._clear_resume(resume_key)
            raise ArtifactAcquisitionIntegrityError(str(exc)) from exc

        token = self.store.begin_staging(descriptor)
        committed = False
        try:
            self.store.append_staging(token, assembled)
            self.store.commit_staging(token, descriptor)
            committed = True
            self.commits += 1
            self.store.clear_resume(resume_key)
            return self.store.snapshot(descriptor)
        finally:
            if not committed and self.store.has_staging(token):
                self.store.abort_staging(token)
                self.aborts += 1
