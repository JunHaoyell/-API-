from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from experiments.concurrent_acquisition_fixture import chunk_plan, descriptor, payload
from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/concurrent-acquisition-enforcement.json"
CRASH_EXIT = 92


def response(data: bytes, etag: str = '"v1"') -> ResponseSpec:
    return ResponseSpec(200, data, {"ETag": etag, "Content-Length": str(len(data))})


def ranged(data: bytes, offset: int, etag: str = '"v1"') -> ResponseSpec:
    body = data[offset:]
    return ResponseSpec(206, body, {
        "ETag": etag,
        "Content-Range": f"bytes {offset}-{len(data)-1}/{len(data)}",
        "Content-Length": str(len(body)),
    })


def make_acquirer(root: str, url: str, desc, *, plan=None, read_size: int = 13):
    store = PersistentArtifactStore(root)
    src = HttpArtifactSourceRegistry(read_size=read_size); src.register_url("s", url)
    base = VerifiedHttpArtifactAcquirer(store, src)
    if plan is None: base.bind(desc, "s")
    else: base.bind_resumable(desc, "s", plan)
    acq = CoordinatedArtifactAcquirer(base, FileAcquisitionCoordinator(root))
    return store, src, base, acq


def run_threads(acq, desc, n: int) -> tuple[list[bytes], list[str]]:
    barrier=threading.Barrier(n); out=[]; err=[]; guard=threading.Lock()
    def runner():
        try:
            barrier.wait(timeout=2); value=acq.acquire(desc).payload
            with guard: out.append(value)
        except Exception as exc:
            with guard: err.append(type(exc).__name__)
    ts=[threading.Thread(target=runner) for _ in range(n)]
    for t in ts:t.start()
    for t in ts:t.join(6)
    for t in ts:
        if t.is_alive(): err.append("thread_timeout")
    return out,err


def worker_cmd(root: str, url: str, *, resumable: bool = False, crash: bool = False) -> list[str]:
    cmd=[sys.executable,"-m","experiments.concurrent_acquisition_worker","--root",root,"--url",url,"--mode","hardened"]
    if resumable: cmd.append("--resumable")
    if crash: cmd.append("--crash-after-first-resume-chunk")
    return cmd


def run_processes(root: str, url: str, n: int, *, resumable: bool=False) -> tuple[list[dict[str,Any]],list[int]]:
    ps=[subprocess.Popen(worker_cmd(root,url,resumable=resumable),cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(n)]
    rows=[];codes=[]
    for p in ps:
        out,err=p.communicate(timeout=8);codes.append(p.returncode)
        if p.returncode==0 and out.strip(): rows.append(json.loads(out.strip().splitlines()[-1]))
        else: rows.append({"ok":False,"stderr":err})
    return rows,codes


def math_model() -> bytes:
    return json.dumps({"program_version":"vdnc.json-output/v1","output":"2"},sort_keys=True,separators=(",",":")).encode()


def program(impl) -> TaskProgram:
    return TaskProgram.from_dict({"goal":"Experiment 031 concurrent VM","final_step":"probe","steps":[{
        "id":"probe","capability":"candidate","fallback_capabilities":[],
        "capability_contract":MATH_CONTRACT.as_dict(),"capability_manifest":BUILTIN_MANIFESTS["tool.math"].as_dict(),
        "implementation_manifests":[impl.as_dict()],"input":{"expression":"1+1"},"max_attempts":1,
        "acceptance":[{"type":"equals","value":"2"}],
    }]})


def run_case(case_id: str) -> dict[str,Any]:
    data=payload();desc=descriptor(data);plan=chunk_plan(data)
    with tempfile.TemporaryDirectory(prefix="vdnc-exp031-enforcement-") as root:
        if case_id=="thread_singleflight_4":
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.12) or response(data))) as server:
                store,src,base,acq=make_acquirer(root,server.url(),desc)
                out,err=run_threads(acq,desc,4)
                return {"ok":len(out)==4 and not err,"requests":len(server.requests),"commits":base.commits,"waited":acq.coordinator.waited_acquisitions,"postlock_cache_hits":acq.postlock_cache_hits,"errors":err}

        if case_id=="process_singleflight_3":
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.18) or response(data))) as server:
                rows,codes=run_processes(root,server.url(),3)
                return {"ok":all(r.get("ok") for r in rows) and codes==[0,0,0],"requests":len(server.requests),"commits":sum(int(r.get("commits",0)) for r in rows),"waited":sum(int(r.get("waited",0)) for r in rows),"postlock_cache_hits":sum(int(r.get("postlock_cache_hits",0)) for r in rows),"codes":codes}

        if case_id=="leader_interruption_follower_takeover":
            def behavior(i,p,h):
                time.sleep(0.10)
                if i==0:return ResponseSpec(200,data[:41],{"ETag":'"v1"',"Content-Length":str(len(data))})
                return response(data)
            with LocalHTTPFixture(behavior) as server:
                store,src,base,acq=make_acquirer(root,server.url(),desc,read_size=11)
                out,err=run_threads(acq,desc,2)
                return {"ok":len(out)==1 and len(err)==1 and out[0]==data and store.snapshot(desc).payload==data,"requests":len(server.requests),"commits":base.commits,"waited":acq.coordinator.waited_acquisitions,"follower_takeovers":acq.follower_takeovers,"errors":err}

        if case_id=="leader_hard_crash_follower_resume":
            def behavior(i,p,h):
                if i==0: time.sleep(0.90)
                rng=h.get("range");off=0 if not rng else int(rng.split("=")[1].split("-")[0])
                return response(data) if off==0 else ranged(data,off)
            with LocalHTTPFixture(behavior) as server:
                leader=subprocess.Popen(worker_cmd(root,server.url(),resumable=True,crash=True),cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                deadline=time.time()+3
                while len(server.requests)<1 and time.time()<deadline: time.sleep(0.01)
                follower=subprocess.Popen(worker_cmd(root,server.url(),resumable=True),cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                lout,lerr=leader.communicate(timeout=8);fout,ferr=follower.communicate(timeout=8)
                fres=json.loads(fout.strip().splitlines()[-1]) if follower.returncode==0 and fout.strip() else {"ok":False}
                final=PersistentArtifactStore(root)
                return {"ok":leader.returncode==CRASH_EXIT and follower.returncode==0 and fres.get("ok") and fres.get("reused_verified_chunks",0)>=1 and final.resume_entries()==0,"requests":len(server.requests),"commits":int(fres.get("commits",0)),"waited":int(fres.get("waited",0)),"crash_exit":leader.returncode,"reused_verified_chunks":int(fres.get("reused_verified_chunks",0)),"resume_entries":final.resume_entries(),"leader_stderr":lerr,"follower_stderr":ferr}

        if case_id=="idle_lockfile_is_not_owner":
            coord=FileAcquisitionCoordinator(root);coord.lock_path_for(desc).touch()
            with LocalHTTPFixture(lambda i,p,h:response(data)) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s");acq=CoordinatedArtifactAcquirer(base,coord)
                snap=acq.acquire(desc)
                return {"ok":snap.payload==data,"requests":len(server.requests),"commits":base.commits,"waited":coord.waited_acquisitions,"lockfile_exists":coord.lock_path_for(desc).exists()}

        if case_id=="different_digest_parallelism":
            a=payload("A");b=payload("B");da=descriptor(a,artifact_id="artifact:same-id");db=descriptor(b,artifact_id="artifact:same-id");rv=threading.Barrier(2);overlap=[]
            def behavior(i,path,h):
                try:rv.wait(timeout=1.5);overlap.append(True)
                except threading.BrokenBarrierError:overlap.append(False)
                return response(a if path.endswith('/a') else b,'"same"')
            with LocalHTTPFixture(behavior) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("a",server.url('/a'));src.register_url("b",server.url('/b'));base=VerifiedHttpArtifactAcquirer(store,src);base.bind(da,"a");base.bind(db,"b");acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));bar=threading.Barrier(2);out=[];err=[]
                def r(d):
                    try:bar.wait(timeout=2);out.append(acq.acquire(d).payload)
                    except Exception as exc:err.append(type(exc).__name__)
                ts=[threading.Thread(target=r,args=(da,)),threading.Thread(target=r,args=(db,))]
                for t in ts:t.start()
                for t in ts:t.join(4)
                return {"ok":len(out)==2 and not err and overlap==[True,True],"requests":len(server.requests),"commits":base.commits,"parallel_overlap":all(overlap) if overlap else False,"different_keys":acq.coordinator.coordination_key(da)!=acq.coordinator.coordination_key(db),"errors":err}

        if case_id=="corrupt_cache_single_repair":
            store=PersistentArtifactStore(root);store.install(desc,data);store.committed_path_for(desc).write_bytes(b"!"*len(data))
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.11) or response(data))) as server:
                src=HttpArtifactSourceRegistry();src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s");acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));out,err=run_threads(acq,desc,3)
                return {"ok":len(out)==3 and not err and all(x==data for x in out),"requests":len(server.requests),"commits":base.commits,"waited":acq.coordinator.waited_acquisitions,"postlock_cache_hits":acq.postlock_cache_hits,"errors":err}

        if case_id=="resumable_singleflight":
            store=PersistentArtifactStore(root);key=store.begin_resume(desc,plan.digest);store.append_resume_chunk(key,data[:32]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
            def behavior(i,p,h):
                time.sleep(0.11);rng=h.get("range");off=0 if not rng else int(rng.split("=")[1].split("-")[0]);return response(data) if off==0 else ranged(data,off)
            with LocalHTTPFixture(behavior) as server:
                src=HttpArtifactSourceRegistry(read_size=17);src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind_resumable(desc,"s",plan);acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));out,err=run_threads(acq,desc,3)
                return {"ok":len(out)==3 and not err and all(x==data for x in out) and src.requested_offsets==[32],"requests":len(server.requests),"commits":base.commits,"waited":acq.coordinator.waited_acquisitions,"postlock_cache_hits":acq.postlock_cache_hits,"offsets":list(src.requested_offsets),"reused_verified_chunks":base.reused_verified_chunks,"errors":err}

        if case_id=="vm_multi_requester_singleflight":
            model=math_model();regs=[];outer=threading.Barrier(3);outputs=[];errors=[]
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.13) or response(model))) as server:
                for _ in range(3):
                    reg=CapabilityRegistry();impl=reg.register_artifact_implementation("candidate",artifact_id="artifact:vm031",payload=model,loader_id="vdnc.json-output/v1",contract=MATH_CONTRACT,capability_id="tool.math")
                    store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry(read_size=7);src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(impl.artifacts[0],"s");acq=CoordinatedArtifactAcquirer(base,FileAcquisitionCoordinator(root));reg.artifacts=store;reg.artifact_sources=src;reg.artifact_acquirer=acq;regs.append((reg,impl,base,acq))
                def r(item):
                    reg,impl,_,_=item
                    try:outer.wait(timeout=2);outputs.append(NeuralCapabilityVM(reg).run(program(impl)).final_output)
                    except Exception as exc:errors.append(type(exc).__name__)
                ts=[threading.Thread(target=r,args=(item,)) for item in regs]
                for t in ts:t.start()
                for t in ts:t.join(6)
                commits=sum(x[2].commits for x in regs);waited=sum(x[3].coordinator.waited_acquisitions for x in regs);hits=sum(x[3].postlock_cache_hits for x in regs);loader_calls=sum(x[0].artifact_loaders.execution_calls for x in regs)
                return {"ok":outputs.count("2")==3 and not errors and loader_calls==3,"requests":len(server.requests),"commits":commits,"waited":waited,"postlock_cache_hits":hits,"loader_calls":loader_calls,"errors":errors}

        raise ValueError(case_id)


def main() -> None:
    ap=argparse.ArgumentParser();ap.add_argument("--output",required=True);args=ap.parse_args();raw=CORPUS.read_bytes();cases=json.loads(raw);rows=[]
    for case in cases:
        obs=run_case(case["id"])
        passed=(obs.get("ok") is True and obs.get("requests")==case["expected_requests"] and obs.get("commits")==case["expected_commits"])
        if case["id"]=="leader_hard_crash_follower_resume": passed=passed and obs.get("crash_exit")==CRASH_EXIT and obs.get("waited",0)>=1 and obs.get("reused_verified_chunks",0)>=1
        if case["id"]=="different_digest_parallelism": passed=passed and obs.get("parallel_overlap") is True and obs.get("different_keys") is True
        if case["id"]=="resumable_singleflight": passed=passed and obs.get("offsets")==[32]
        if case["id"]=="vm_multi_requester_singleflight": passed=passed and obs.get("loader_calls")==3
        rows.append({**case,**obs,"passed":passed})
    report={
        "experiment":31,"corpus_sha256":hashlib.sha256(raw).hexdigest(),"total":len(rows),"passed":sum(r["passed"] for r in rows),
        "expected_http_requests":sum(r["expected_requests"] for r in rows),"actual_http_requests":sum(int(r.get("requests",0)) for r in rows),
        "expected_commits":sum(r["expected_commits"] for r in rows),"actual_commits":sum(int(r.get("commits",0)) for r in rows),
        "hard_crash_cases":1,"expected_crash_exit":CRASH_EXIT,"actual_crash_exit":next(r.get("crash_exit") for r in rows if r["id"]=="leader_hard_crash_follower_resume"),
        "waited_acquisitions":sum(int(r.get("waited",0)) for r in rows),"postlock_cache_reuses":sum(int(r.get("postlock_cache_hits",0)) for r in rows),
        "model_calls":0,"results":rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__=="__main__":main()
