from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from experiments.concurrent_acquisition_fixture import chunk_plan, descriptor, payload
from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from vdnc_vm.acquisition import ArtifactAcquisitionInterruptedError
from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.persistent_store import PersistentArtifactStore

ROOT = Path(__file__).resolve().parents[1]


def full_response(data: bytes, *, etag: str = '"v1"') -> ResponseSpec:
    return ResponseSpec(200, data, {"ETag": etag, "Content-Length": str(len(data))})


class ConcurrentAcquisitionTests(unittest.TestCase):
    def test_four_threads_singleflight_one_http_request(self):
        data = payload(); desc = descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            def behavior(i, p, h):
                time.sleep(0.12)
                return full_response(data)
            with LocalHTTPFixture(behavior) as server:
                store = PersistentArtifactStore(root)
                sources = HttpArtifactSourceRegistry(read_size=11); sources.register_url("s", server.url())
                base = VerifiedHttpArtifactAcquirer(store, sources); base.bind(desc, "s")
                acq = CoordinatedArtifactAcquirer(base, FileAcquisitionCoordinator(root))
                barrier = threading.Barrier(4); outputs=[]; errors=[]
                def run():
                    try:
                        barrier.wait(); outputs.append(acq.acquire(desc).payload)
                    except Exception as exc: errors.append(exc)
                threads=[threading.Thread(target=run) for _ in range(4)]
                for t in threads:t.start()
                for t in threads:t.join(4)
                self.assertFalse(errors); self.assertEqual(outputs,[data]*4)
                self.assertEqual(len(server.requests),1); self.assertEqual(base.acquisition_calls,1); self.assertEqual(base.commits,1)
                self.assertGreaterEqual(acq.coordinator.waited_acquisitions,3)
                self.assertEqual(acq.postlock_cache_hits,3)

    def test_waiting_follower_takes_over_after_leader_interruption(self):
        data=payload(); desc=descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            def behavior(i,p,h):
                time.sleep(0.08)
                if i == 0:
                    return ResponseSpec(200,data[:41],{"ETag":'"v1"',"Content-Length":str(len(data))})
                return full_response(data)
            with LocalHTTPFixture(behavior) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry(read_size=13);src.register_url("s",server.url())
                base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s")
                acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));barrier=threading.Barrier(2);results=[]
                def run():
                    try: barrier.wait();results.append(("ok",acq.acquire(desc).payload))
                    except Exception as exc:results.append((type(exc).__name__,None))
                ts=[threading.Thread(target=run) for _ in range(2)]
                for t in ts:t.start()
                for t in ts:t.join(4)
                self.assertEqual(sum(1 for k,_ in results if k=="ok"),1)
                self.assertTrue(any(k=="ArtifactAcquisitionInterruptedError" for k,_ in results))
                self.assertEqual(len(server.requests),2); self.assertEqual(base.commits,1)
                self.assertEqual(store.snapshot(desc).payload,data)
                self.assertGreaterEqual(acq.follower_takeovers,1)

    def test_same_artifact_id_different_digest_does_not_share_lock(self):
        a=payload("A");b=payload("B");da=descriptor(a,artifact_id="artifact:same-id");db=descriptor(b,artifact_id="artifact:same-id")
        rendezvous=threading.Barrier(2); concurrent=[]
        with tempfile.TemporaryDirectory() as root:
            def behavior(i,path,h):
                try:
                    rendezvous.wait(timeout=1.5); concurrent.append(True)
                except threading.BrokenBarrierError:
                    concurrent.append(False)
                return full_response(a if path.endswith("/a") else b,etag='"same"')
            with LocalHTTPFixture(behavior) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("a",server.url('/a'));src.register_url("b",server.url('/b'))
                base=VerifiedHttpArtifactAcquirer(store,src);base.bind(da,"a");base.bind(db,"b")
                acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));outer=threading.Barrier(2);out=[]
                def run(d): outer.wait();out.append(acq.acquire(d).payload)
                ts=[threading.Thread(target=run,args=(da,)),threading.Thread(target=run,args=(db,))]
                for t in ts:t.start()
                for t in ts:t.join(4)
                self.assertCountEqual(out,[a,b]);self.assertEqual(len(server.requests),2);self.assertEqual(concurrent,[True,True])
                self.assertNotEqual(acq.coordinator.coordination_key(da),acq.coordinator.coordination_key(db))

    def test_two_processes_singleflight_one_http_request(self):
        data=payload()
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.15) or full_response(data))) as server:
                cmd=[sys.executable,"-m","experiments.concurrent_acquisition_worker","--root",root,"--url",server.url(),"--mode","hardened"]
                ps=[subprocess.Popen(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(2)]
                results=[]
                for p in ps:
                    out,err=p.communicate(timeout=6);self.assertEqual(p.returncode,0,err);results.append(json.loads(out.strip().splitlines()[-1]))
                self.assertTrue(all(r["ok"] for r in results));self.assertEqual(len(server.requests),1)

    def test_hard_crashed_leader_releases_lock_and_follower_resumes(self):
        data=payload(); plan=chunk_plan(data)
        with tempfile.TemporaryDirectory() as root:
            def behavior(i,p,h):
                off=0
                rng=h.get("range")
                if rng:off=int(rng.split("=")[1].split("-")[0])
                body=data[off:]
                if off:
                    return ResponseSpec(206,body,{"ETag":'"v1"',"Content-Range":f"bytes {off}-{len(data)-1}/{len(data)}","Content-Length":str(len(body))})
                return full_response(data)
            with LocalHTTPFixture(behavior) as server:
                crash=[sys.executable,"-m","experiments.concurrent_acquisition_worker","--root",root,"--url",server.url(),"--mode","hardened","--resumable","--crash-after-first-resume-chunk"]
                p=subprocess.run(crash,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=6)
                self.assertEqual(p.returncode,92,p.stderr)
                follow=[sys.executable,"-m","experiments.concurrent_acquisition_worker","--root",root,"--url",server.url(),"--mode","hardened","--resumable"]
                q=subprocess.run(follow,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=6)
                self.assertEqual(q.returncode,0,q.stderr);res=json.loads(q.stdout.strip().splitlines()[-1])
                self.assertTrue(res["ok"]);self.assertGreaterEqual(res["reused_verified_chunks"],1)
                self.assertEqual(PersistentArtifactStore(root).resume_entries(),0)
                # Persistent rendezvous files may remain, but no held state is inferred from existence.
                self.assertTrue(any((Path(root)/"locks").glob("*.lock")))

    def test_sequential_cache_hit_skips_second_lease_and_http(self):
        data=payload(); desc=descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(lambda i,p,h:full_response(data)) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("s",server.url())
                base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s")
                coord=FileAcquisitionCoordinator(root);acq=CoordinatedArtifactAcquirer(base,coord)
                self.assertEqual(acq.acquire(desc).payload,data)
                first_locks=coord.lock_acquisitions
                self.assertEqual(acq.acquire(desc).payload,data)
                self.assertEqual(len(server.requests),1);self.assertEqual(coord.lock_acquisitions,first_locks)
                self.assertEqual(acq.prelock_cache_hits,1)

    def test_idle_lockfile_existence_is_not_treated_as_ownership(self):
        data=payload(); desc=descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            coord=FileAcquisitionCoordinator(root);coord.lock_path_for(desc).touch()
            with LocalHTTPFixture(lambda i,p,h:full_response(data)) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("s",server.url())
                base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s");acq=CoordinatedArtifactAcquirer(base,coord)
                self.assertEqual(acq.acquire(desc).payload,data);self.assertEqual(len(server.requests),1)

    def test_three_threads_corrupt_cache_performs_one_repair_download(self):
        data=payload(); desc=descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root);store.install(desc,data);store.committed_path_for(desc).write_bytes(b"X"*len(data))
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.1) or full_response(data))) as server:
                src=HttpArtifactSourceRegistry();src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s")
                acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));barrier=threading.Barrier(3);out=[];err=[]
                def run():
                    try: barrier.wait();out.append(acq.acquire(desc).payload)
                    except Exception as exc:err.append(exc)
                ts=[threading.Thread(target=run) for _ in range(3)]
                for t in ts:t.start()
                for t in ts:t.join(4)
                self.assertFalse(err);self.assertEqual(out,[data]*3);self.assertEqual(len(server.requests),1);self.assertEqual(base.commits,1)

    def test_three_threads_resumable_checkpoint_is_consumed_by_one_downloader(self):
        data=payload(); desc=descriptor(data);plan=chunk_plan(data)
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root);key=store.begin_resume(desc,plan.digest);store.append_resume_chunk(key,data[:32]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
            def behavior(i,p,h):
                off=int(h.get("range","bytes=0-").split("=")[1].split("-")[0]);body=data[off:]
                if off:
                    return ResponseSpec(206,body,{"ETag":'"v1"',"Content-Range":f"bytes {off}-{len(data)-1}/{len(data)}","Content-Length":str(len(body))})
                return full_response(data)
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.1) or behavior(i,p,h))) as server:
                src=HttpArtifactSourceRegistry(read_size=17);src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind_resumable(desc,"s",plan)
                acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));barrier=threading.Barrier(3);out=[]
                def run():barrier.wait();out.append(acq.acquire(desc).payload)
                ts=[threading.Thread(target=run) for _ in range(3)]
                for t in ts:t.start()
                for t in ts:t.join(4)
                self.assertEqual(out,[data]*3);self.assertEqual(len(server.requests),1);self.assertEqual(src.requested_offsets,[32]);self.assertEqual(base.reused_verified_chunks,1)

    def test_failed_leader_never_publishes_bad_content_for_waiter(self):
        data=payload(); bad=payload("B");desc=descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.07) or full_response(bad))) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s")
                acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));barrier=threading.Barrier(2);errors=[]
                def run():
                    try:barrier.wait();acq.acquire(desc)
                    except Exception as exc:errors.append(type(exc).__name__)
                ts=[threading.Thread(target=run) for _ in range(2)]
                for t in ts:t.start()
                for t in ts:t.join(4)
                self.assertEqual(len(errors),2);self.assertEqual(len(server.requests),2);self.assertEqual(base.commits,0)
                from vdnc_vm.artifacts import ArtifactUnavailableError
                with self.assertRaises(ArtifactUnavailableError):store.snapshot(desc)

    def test_live_lease_protects_staging_from_concurrent_recovery(self):
        data=payload();desc=descriptor(data)
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root);coord=FileAcquisitionCoordinator(root)
            with coord.hold(desc):
                token=store.begin_staging(desc);store.append_staging(token,data[:17])
                reopened=PersistentArtifactStore(root)
                self.assertTrue(reopened.has_staging(token))
            cleaned=PersistentArtifactStore(root)
            self.assertFalse(cleaned.has_staging(token))

    def test_live_lease_protects_resume_temp_from_concurrent_recovery(self):
        data=payload();desc=descriptor(data);plan=chunk_plan(data)
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root);coord=FileAcquisitionCoordinator(root)
            with coord.hold(desc):
                key=store.begin_resume(desc,plan.digest)
                temp=store.resume_path_for(desc,plan.digest)/".chunk-00000000.bin.tmp.synthetic"
                temp.write_bytes(data[:5])
                reopened=PersistentArtifactStore(root)
                self.assertTrue(temp.exists());self.assertEqual(reopened.resume_entries(),1)
            cleaned=PersistentArtifactStore(root)
            self.assertFalse(temp.exists());self.assertEqual(cleaned.resume_entries(),1)


if __name__ == "__main__":
    unittest.main()
