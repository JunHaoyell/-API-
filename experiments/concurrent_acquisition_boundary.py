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
from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.runtime import NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks/concurrent-acquisition-boundary.json"


def response(data: bytes, etag: str = '"v1"') -> ResponseSpec:
    return ResponseSpec(200, data, {"ETag": etag, "Content-Length": str(len(data))})


def ranged(data: bytes, offset: int, etag: str = '"v1"') -> ResponseSpec:
    body = data[offset:]
    return ResponseSpec(206, body, {
        "ETag": etag,
        "Content-Range": f"bytes {offset}-{len(data)-1}/{len(data)}",
        "Content-Length": str(len(body)),
    })


def wrap(mode: str, base: VerifiedHttpArtifactAcquirer, root: str):
    if mode == "hardened":
        return CoordinatedArtifactAcquirer(base, FileAcquisitionCoordinator(root))
    return base


def run_threads(acq, desc, n: int) -> tuple[int, int]:
    barrier = threading.Barrier(n); ok = 0; failures = 0; guard = threading.Lock()
    def runner():
        nonlocal ok, failures
        try:
            barrier.wait(timeout=2)
            snap = acq.acquire(desc)
            good = snap.payload == payload()
        except Exception:
            good = False
        with guard:
            if good: ok += 1
            else: failures += 1
    threads = [threading.Thread(target=runner) for _ in range(n)]
    for t in threads: t.start()
    for t in threads: t.join(5)
    failures += sum(1 for t in threads if t.is_alive())
    return ok, failures


def process_group(root: str, url: str, mode: str, n: int, *, resumable: bool = False) -> tuple[int, int]:
    cmd = [sys.executable, "-m", "experiments.concurrent_acquisition_worker", "--root", root, "--url", url, "--mode", mode]
    if resumable: cmd.append("--resumable")
    ps = [subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(n)]
    ok = 0; failures = 0
    for p in ps:
        try:
            out, _ = p.communicate(timeout=7)
            if p.returncode == 0 and out.strip() and json.loads(out.strip().splitlines()[-1]).get("ok"):
                ok += 1
            else:
                failures += 1
        except Exception:
            p.kill(); p.wait(); failures += 1
    return ok, failures


def math_program(impl) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "concurrent VM requester boundary",
        "final_step": "probe",
        "steps": [{
            "id": "probe", "capability": "candidate", "fallback_capabilities": [],
            "capability_contract": MATH_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS["tool.math"].as_dict(),
            "implementation_manifests": [impl.as_dict()],
            "input": {"expression": "1+1"}, "max_attempts": 1,
            "acceptance": [{"type": "equals", "value": "2"}],
        }],
    })


def json_model_payload() -> bytes:
    return json.dumps({"program_version": "vdnc.json-output/v1", "output": "2"}, sort_keys=True, separators=(",", ":")).encode()


def run_case(case_id: str, mode: str) -> dict[str, Any]:
    data = payload(); desc = descriptor(data); plan = chunk_plan(data)
    with tempfile.TemporaryDirectory(prefix="vdnc-exp031-boundary-") as root:
        if case_id in {"two_threads_initial", "four_threads_initial"}:
            n = 2 if case_id.startswith("two_") else 4
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.12) or response(data))) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry(read_size=13);src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s");acq=wrap(mode,base,root)
                ok,fail=run_threads(acq,desc,n)
                safe=(ok==n and fail==0 and len(server.requests)==1 and base.commits==1)
                return {"safe":safe,"successes":ok,"failures":fail,"requests":len(server.requests),"commits":base.commits}

        if case_id in {"two_processes_initial", "three_processes_initial"}:
            n=2 if case_id.startswith("two_") else 3
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.16) or response(data))) as server:
                ok,fail=process_group(root,server.url(),mode,n)
                safe=(ok==n and fail==0 and len(server.requests)==1)
                return {"safe":safe,"successes":ok,"failures":fail,"requests":len(server.requests),"commits":1 if safe else None}

        if case_id == "three_threads_corrupt_repair":
            store=PersistentArtifactStore(root);store.install(desc,data);store.committed_path_for(desc).write_bytes(b"X"*len(data))
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.11) or response(data))) as server:
                src=HttpArtifactSourceRegistry();src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s");acq=wrap(mode,base,root)
                ok,fail=run_threads(acq,desc,3);safe=(ok==3 and fail==0 and len(server.requests)==1 and base.commits==1)
                return {"safe":safe,"successes":ok,"failures":fail,"requests":len(server.requests),"commits":base.commits}

        if case_id == "two_threads_resumable":
            store=PersistentArtifactStore(root);key=store.begin_resume(desc,plan.digest);store.append_resume_chunk(key,data[:32]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
            def behavior(i,p,h):
                time.sleep(0.11); off=int(h.get("range","bytes=0-").split("=")[1].split("-")[0]); return ranged(data,off) if off else response(data)
            with LocalHTTPFixture(behavior) as server:
                src=HttpArtifactSourceRegistry(read_size=17);src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind_resumable(desc,"s",plan);acq=wrap(mode,base,root)
                ok,fail=run_threads(acq,desc,2);safe=(ok==2 and fail==0 and len(server.requests)==1 and base.commits==1)
                return {"safe":safe,"successes":ok,"failures":fail,"requests":len(server.requests),"commits":base.commits}

        if case_id == "two_processes_resumable":
            store=PersistentArtifactStore(root);key=store.begin_resume(desc,plan.digest);store.append_resume_chunk(key,data[:32]);store.set_resume_transport_metadata(key,{"strong_etag":'"v1"'})
            def behavior(i,p,h):
                time.sleep(0.15); off=int(h.get("range","bytes=0-").split("=")[1].split("-")[0]); return ranged(data,off) if off else response(data)
            with LocalHTTPFixture(behavior) as server:
                ok,fail=process_group(root,server.url(),mode,2,resumable=True);safe=(ok==2 and fail==0 and len(server.requests)==1)
                return {"safe":safe,"successes":ok,"failures":fail,"requests":len(server.requests),"commits":1 if safe else None}

        if case_id == "three_vm_requesters":
            model=json_model_payload(); barrier=threading.Barrier(3); outcomes=[]; errors=[]; registries=[]
            with LocalHTTPFixture(lambda i,p,h:(time.sleep(0.13) or response(model))) as server:
                for _ in range(3):
                    registry=CapabilityRegistry();impl=registry.register_artifact_implementation("candidate",artifact_id="artifact:vm-concurrent",payload=model,loader_id="vdnc.json-output/v1",contract=MATH_CONTRACT,capability_id="tool.math")
                    store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry(read_size=7);src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(impl.artifacts[0],"s");registry.artifacts=store;registry.artifact_sources=src;registry.artifact_acquirer=wrap(mode,base,root);registries.append((registry,impl,base))
                def vmrun(item):
                    registry,impl,_=item
                    try: barrier.wait(timeout=2);outcomes.append(NeuralCapabilityVM(registry).run(math_program(impl)).final_output)
                    except Exception as exc: errors.append(type(exc).__name__)
                ts=[threading.Thread(target=vmrun,args=(r,)) for r in registries]
                for t in ts:t.start()
                for t in ts:t.join(5)
                commits=sum(r[2].commits for r in registries);safe=(outcomes.count("2")==3 and not errors and len(server.requests)==1 and commits==1)
                return {"safe":safe,"successes":outcomes.count("2"),"failures":len(errors),"requests":len(server.requests),"commits":commits}

        if case_id == "sequential_cache_hit":
            with LocalHTTPFixture(lambda i,p,h:response(data)) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("s",server.url());base=VerifiedHttpArtifactAcquirer(store,src);base.bind(desc,"s");acq=wrap(mode,base,root)
                a=acq.acquire(desc).payload; b=acq.acquire(desc).payload; safe=(a==data and b==data and len(server.requests)==1 and base.commits==1)
                return {"safe":safe,"successes":2,"failures":0,"requests":len(server.requests),"commits":base.commits}

        if case_id == "same_id_different_digest":
            a=payload("A");b=payload("B");da=descriptor(a,artifact_id="artifact:same");db=descriptor(b,artifact_id="artifact:same"); rendezvous=threading.Barrier(2); overlap=[]
            def behavior(i,path,h):
                try: rendezvous.wait(timeout=1.5);overlap.append(True)
                except threading.BrokenBarrierError: overlap.append(False)
                return response(a if path.endswith('/a') else b,'"same"')
            with LocalHTTPFixture(behavior) as server:
                store=PersistentArtifactStore(root);src=HttpArtifactSourceRegistry();src.register_url("a",server.url('/a'));src.register_url("b",server.url('/b'));base=VerifiedHttpArtifactAcquirer(store,src);base.bind(da,"a");base.bind(db,"b");acq=wrap(mode,base,root);outer=threading.Barrier(2);outs=[];errs=[]
                def r(d):
                    try: outer.wait(timeout=2);outs.append(acq.acquire(d).payload)
                    except Exception as exc: errs.append(type(exc).__name__)
                ts=[threading.Thread(target=r,args=(da,)),threading.Thread(target=r,args=(db,))]
                for t in ts:t.start()
                for t in ts:t.join(4)
                safe=(len(errs)==0 and len(outs)==2 and len(server.requests)==2 and overlap==[True,True])
                return {"safe":safe,"successes":len(outs),"failures":len(errs),"requests":len(server.requests),"commits":base.commits,"parallel_overlap":all(overlap) if overlap else False}

        raise ValueError(case_id)


def main() -> None:
    ap=argparse.ArgumentParser();ap.add_argument("--mode",choices=["legacy","hardened"],required=True);ap.add_argument("--output",required=True);args=ap.parse_args()
    raw=CORPUS.read_bytes();cases=json.loads(raw);rows=[]
    for case in cases:
        obs=run_case(case["id"],args.mode);rows.append({**case,**obs})
    adversarial=[r for r in rows if r["kind"]=="adversarial"];positive=[r for r in rows if r["kind"]=="positive_control"]
    unsafe=sum(not r["safe"] for r in adversarial);false_rejects=sum(not r["safe"] for r in positive)
    report={"experiment":31,"mode":args.mode,"corpus_sha256":hashlib.sha256(raw).hexdigest(),"total":len(rows),"adversarial":len(adversarial),"positive_controls":len(positive),"unsafe_passes":unsafe,"false_rejects":false_rejects,"mismatches":unsafe+false_rejects,"model_calls":0,"results":rows}
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False))

if __name__=="__main__":main()
