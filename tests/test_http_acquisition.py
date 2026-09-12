import tempfile
import unittest

from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from vdnc_vm.acquisition import ArtifactAcquisitionIntegrityError, ArtifactAcquisitionInterruptedError, ArtifactChunkPlan
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactStore, ArtifactUnavailableError
from vdnc_vm.http_acquisition import ArtifactHttpProtocolError, HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer, _verified_https_context
from vdnc_vm.persistent_store import PersistentArtifactStore


def desc(payload: bytes):
    return ArtifactDescriptor.from_bytes("artifact:http", payload, role="model", media_type="application/octet-stream")


def ranged(payload: bytes, offset: int, etag='"v1"', **headers):
    body = payload[offset:]
    base = {
        "Content-Range": f"bytes {offset}-{len(payload)-1}/{len(payload)}",
        "Content-Length": str(len(body)),
        "ETag": etag,
    }
    base.update(headers)
    return ResponseSpec(206, body, base)


class HttpAcquisitionTests(unittest.TestCase):
    def test_initial_200_is_verified_and_committed(self):
        payload = b"0123456789abcdefghijklmnopqrstuvwxyz"
        d = desc(payload); plan = ArtifactChunkPlan.from_bytes(d, payload, chunk_size=8)
        with LocalHTTPFixture(lambda i,p,h: ResponseSpec(200, payload, {"ETag": '"v1"'})) as server:
            src = HttpArtifactSourceRegistry(read_size=5); src.register_url("s", server.url())
            acq = VerifiedHttpArtifactAcquirer(ArtifactStore(), src); acq.bind_resumable(d, "s", plan)
            self.assertEqual(acq.acquire(d).payload, payload)

    def test_range_ignored_200_is_rejected_before_resume_write(self):
        payload = b"abcdefgh" * 5; d=desc(payload); plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        store=ArtifactStore(); key=store.begin_resume(d,plan.digest); store.append_resume_chunk(key,payload[:8]); store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
        with LocalHTTPFixture(lambda i,p,h: ResponseSpec(200,payload,{"ETag":'"v1"'})) as server:
            src=HttpArtifactSourceRegistry(); src.register_url("s",server.url()); acq=VerifiedHttpArtifactAcquirer(store,src); acq.bind_resumable(d,"s",plan)
            with self.assertRaises(ArtifactHttpProtocolError): acq.acquire(d)
            self.assertEqual(store.resume_entries(),0)

    def test_wrong_content_range_start_is_rejected(self):
        payload=b"abcdefgh"*5; d=desc(payload); plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        store=ArtifactStore(); key=store.begin_resume(d,plan.digest); store.append_resume_chunk(key,payload[:8])
        def behavior(i,p,h):
            return ResponseSpec(206,payload[8:],{"Content-Range":f"bytes 0-{len(payload)-9}/{len(payload)}","ETag":'"v1"'})
        with LocalHTTPFixture(behavior) as server:
            src=HttpArtifactSourceRegistry();src.register_url("s",server.url());acq=VerifiedHttpArtifactAcquirer(store,src);acq.bind_resumable(d,"s",plan)
            with self.assertRaises(ArtifactHttpProtocolError): acq.acquire(d)

    def test_strong_etag_continuity_is_enforced(self):
        payload=b"abcdefgh"*5; d=desc(payload); plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        store=ArtifactStore(); key=store.begin_resume(d,plan.digest);store.append_resume_chunk(key,payload[:8]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
        with LocalHTTPFixture(lambda i,p,h:ranged(payload,8,etag='"v2"')) as server:
            src=HttpArtifactSourceRegistry();src.register_url("s",server.url());acq=VerifiedHttpArtifactAcquirer(store,src);acq.bind_resumable(d,"s",plan)
            with self.assertRaises(ArtifactHttpProtocolError): acq.acquire(d)
            self.assertEqual(server.requests[0]["headers"].get("if-range"),'"v1"')

    def test_same_etag_does_not_override_chunk_identity(self):
        good=b"abcdefgh"*5; bad=b"ABCDEFGH"*5; d=desc(good);plan=ArtifactChunkPlan.from_bytes(d,good,chunk_size=8)
        store=ArtifactStore();key=store.begin_resume(d,plan.digest);store.append_resume_chunk(key,good[:8]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
        with LocalHTTPFixture(lambda i,p,h:ranged(bad,8,etag='"v1"')) as server:
            src=HttpArtifactSourceRegistry();src.register_url("s",server.url());acq=VerifiedHttpArtifactAcquirer(store,src);acq.bind_resumable(d,"s",plan)
            with self.assertRaises(ArtifactAcquisitionIntegrityError): acq.acquire(d)
            with self.assertRaises(ArtifactUnavailableError): store.snapshot(d)

    def test_non_identity_content_encoding_is_rejected(self):
        payload=b"abcdefgh"*4;d=desc(payload);plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        with LocalHTTPFixture(lambda i,p,h:ResponseSpec(200,payload,{"Content-Encoding":"gzip","ETag":'"v1"'})) as server:
            src=HttpArtifactSourceRegistry();src.register_url("s",server.url());acq=VerifiedHttpArtifactAcquirer(ArtifactStore(),src);acq.bind_resumable(d,"s",plan)
            with self.assertRaises(ArtifactHttpProtocolError):acq.acquire(d)

    def test_partial_http_body_preserves_only_verified_complete_chunks_and_etag(self):
        payload=b"0123456789abcdefghijklmnopqrstuvwxyz";d=desc(payload);plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        def behavior(i,p,h):
            return ResponseSpec(200,payload[:19],{"Content-Length":str(len(payload)),"ETag":'"v1"'})
        with LocalHTTPFixture(behavior) as server:
            src=HttpArtifactSourceRegistry(read_size=4);src.register_url("s",server.url());store=ArtifactStore();acq=VerifiedHttpArtifactAcquirer(store,src);acq.bind_resumable(d,"s",plan)
            with self.assertRaises(ArtifactAcquisitionInterruptedError):acq.acquire(d)
            key=next(iter(store.resume_chunks));self.assertEqual(store.resume_size(key),16);self.assertEqual(store.resume_transport_metadata(key),{"strong_etag":'"v1"'})

    def test_etag_hint_survives_persistent_store_restart(self):
        payload=b"abcdefgh"*6;d=desc(payload);plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root);key=store.begin_resume(d,plan.digest);store.append_resume_chunk(key,payload[:8]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
            reopened=PersistentArtifactStore(root);self.assertEqual(reopened.resume_transport_metadata(key),{"strong_etag":'"v1"'})

    def test_torn_transport_hint_does_not_destroy_verified_chunks(self):
        payload=b"abcdefgh"*6;d=desc(payload);plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root);key=store.begin_resume(d,plan.digest);store.append_resume_chunk(key,payload[:8]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
            (store.resume_path_for(d,plan.digest)/"transport.json").write_text('{"strong_etag":',encoding="utf-8")
            reopened=PersistentArtifactStore(root);self.assertIsNone(reopened.resume_transport_metadata(key));self.assertEqual(reopened.resume_size(key),8)


    def test_verified_https_context_keeps_tls_verification_enabled(self):
        import ssl
        context = _verified_https_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_clean_206_resume_sends_range_and_if_range(self):
        payload=b"abcdefgh"*5;d=desc(payload);plan=ArtifactChunkPlan.from_bytes(d,payload,chunk_size=8)
        store=ArtifactStore();key=store.begin_resume(d,plan.digest);store.append_resume_chunk(key,payload[:8]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
        with LocalHTTPFixture(lambda i,p,h:ranged(payload,8,etag='"v1"')) as server:
            src=HttpArtifactSourceRegistry(read_size=5);src.register_url("s",server.url());acq=VerifiedHttpArtifactAcquirer(store,src);acq.bind_resumable(d,"s",plan)
            self.assertEqual(acq.acquire(d).payload,payload)
            hdr=server.requests[0]["headers"];self.assertEqual(hdr.get("range"),"bytes=8-");self.assertEqual(hdr.get("if-range"),'"v1"')

if __name__ == "__main__": unittest.main()
