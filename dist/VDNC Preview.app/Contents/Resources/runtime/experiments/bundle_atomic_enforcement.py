from __future__ import annotations
import argparse, hashlib, json, subprocess, sys, tempfile, threading
from pathlib import Path
from experiments.bundle_atomic_fixture import make_registered, payload_map, task
from vdnc_vm.acquisition import ArtifactSourceRegistry, VerifiedArtifactAcquirer
from vdnc_vm.bundles import PersistentBundlePublicationStore
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT=Path(__file__).resolve().parents[1];CORPUS=ROOT/'benchmarks/bundle-atomic-enforcement.json'


def wire(reg,impl,root,payloads,broken=None):
    store=PersistentArtifactStore(root);src=ArtifactSourceRegistry();acq=VerifiedArtifactAcquirer(store,src)
    for d in impl.artifacts:
        sid='src:'+d.artifact_id;p=payloads[d.artifact_id]
        if d.artifact_id==broken:
            def bad(data=p):
                yield data[:max(1,len(data)//2)];raise RuntimeError('interrupted')
            src.register(sid,bad)
        else:src.register_bytes(sid,p,chunk_size=5)
        acq.bind(d,sid)
    reg.artifacts=store;reg.artifact_sources=src;reg.artifact_acquirer=acq;reg.bundle_publications=PersistentBundlePublicationStore(root)
    return store,acq


def install_generation(root,impl,payloads):
    store=PersistentArtifactStore(root)
    for d in impl.artifacts:
        try: store.snapshot(d)
        except Exception: store.install(d,payloads[d.artifact_id])
    PersistentBundlePublicationStore(root).publish(impl)


def run_case(case_id):
    oldreg,old=make_registered('v1'); reg,impl=make_registered('v2'); oldp=payload_map('v1'); newp=payload_map('v2')
    with tempfile.TemporaryDirectory() as root:
        if case_id=='initial_bundle_acquisition_executes':
            _,acq=wire(reg,impl,root,newp);before=reg.artifact_loaders.execution_calls
            out=NeuralCapabilityVM(reg).run(task(impl)).final_output
            return {'observed':'completed','loader_calls':reg.artifact_loaders.execution_calls-before,'acquisitions':acq.acquisition_calls,'bundle_publications':reg.bundle_publications.publication_calls,'output':out}
        if case_id=='late_artifact_failure_stops_before_loader':
            _,acq=wire(reg,impl,root,newp,broken='artifact:bundle:03-config');before=reg.artifact_loaders.execution_calls
            try:NeuralCapabilityVM(reg).run(task(impl));observed='completed'
            except ExecutionFailed:observed='failed'
            return {'observed':observed,'loader_calls':reg.artifact_loaders.execution_calls-before,'acquisitions':acq.acquisition_calls,'bundle_publications':reg.bundle_publications.publication_calls,'active':reg.bundle_publications.active_generation('candidate')}
        if case_id=='old_generation_survives_failed_update':
            install_generation(root,old,oldp);_,acq=wire(reg,impl,root,newp,broken='artifact:bundle:03-config');before=reg.artifact_loaders.execution_calls
            try:NeuralCapabilityVM(reg).run(task(impl));observed='completed'
            except ExecutionFailed:observed='failed'
            return {'observed':observed,'loader_calls':reg.artifact_loaders.execution_calls-before,'acquisitions':acq.acquisition_calls,'bundle_publications':reg.bundle_publications.publication_calls,'old_preserved':reg.bundle_publications.active_generation('candidate')==old.digest}
        if case_id=='retry_reuses_partial_cache_and_publishes':
            _,acq=wire(reg,impl,root,newp,broken='artifact:bundle:03-config')
            try:NeuralCapabilityVM(reg).run(task(impl))
            except ExecutionFailed:pass
            first=acq.acquisition_calls;src=ArtifactSourceRegistry();acq2=VerifiedArtifactAcquirer(reg.artifacts,src)
            for d in impl.artifacts:
                sid='retry:'+d.artifact_id;src.register_bytes(sid,newp[d.artifact_id],chunk_size=4);acq2.bind(d,sid)
            reg.artifact_sources=src;reg.artifact_acquirer=acq2;before=reg.artifact_loaders.execution_calls
            out=NeuralCapabilityVM(reg).run(task(impl)).final_output
            return {'observed':'completed','loader_calls':reg.artifact_loaders.execution_calls-before,'acquisitions':first+acq2.acquisition_calls,'retry_acquisitions':acq2.acquisition_calls,'bundle_publications':reg.bundle_publications.publication_calls,'output':out}
        if case_id in {'tampered_active_pointer_self_heals','tampered_generation_receipt_self_heals'}:
            store=PersistentArtifactStore(root)
            for d in impl.artifacts:store.install(d,newp[d.artifact_id])
            pubs=PersistentBundlePublicationStore(root);pubs.publish(impl)
            if case_id.startswith('tampered_active'):
                path=pubs._active_path('candidate');raw=json.loads(path.read_text());raw['receipt_sha256']='sha256:'+'0'*64;path.write_text(json.dumps(raw))
            else:
                path=pubs._generation_path(impl);raw=json.loads(path.read_text());raw['artifact_sha256'][0]='sha256:'+'0'*64;path.write_text(json.dumps(raw))
            reg.artifacts=PersistentArtifactStore(root);reg.artifact_acquirer=VerifiedArtifactAcquirer(reg.artifacts,ArtifactSourceRegistry());reg.bundle_publications=PersistentBundlePublicationStore(root)
            before=reg.artifact_loaders.execution_calls;out=NeuralCapabilityVM(reg).run(task(impl)).final_output
            return {'observed':'completed','loader_calls':reg.artifact_loaders.execution_calls-before,'acquisitions':0,'bundle_publications':reg.bundle_publications.publication_calls,'output':out}
        if case_id in {'hard_crash_before_pointer_preserves_old','hard_crash_after_pointer_exposes_new'}:
            PersistentBundlePublicationStore(root).publish(old)
            after=case_id.endswith('exposes_new');point='bundle_active:after_replace' if after else 'bundle_active:after_temp_fsync';code=94 if after else 93
            cmd=[sys.executable,'-m','experiments.bundle_publication_crash_worker','--root',root,'--tag','v2','--point',point,'--exit',str(code)]
            p=subprocess.run(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=5);pub=PersistentBundlePublicationStore(root)
            observed='new_active' if pub.active_generation('candidate')==impl.digest else 'old_active'
            return {'observed':observed,'loader_calls':0,'crash_exit':p.returncode,'acquisitions':0,'bundle_publications':0}
        if case_id=='two_requesters_publish_once':
            regs=[]
            for _ in range(2):
                r,i=make_registered('v2');_,a=wire(r,i,root,newp);regs.append((r,i,a))
            barrier=threading.Barrier(2);outs=[];errs=[]
            def go(item):
                r,i,_=item
                try:barrier.wait(timeout=2);outs.append(NeuralCapabilityVM(r).run(task(i)).final_output)
                except Exception as e:errs.append(type(e).__name__)
            ts=[threading.Thread(target=go,args=(x,)) for x in regs]
            for t in ts:t.start()
            for t in ts:t.join(5)
            return {'observed':'completed_twice' if outs.count('2')==2 and not errs else 'failed','loader_calls':sum(x[0].artifact_loaders.execution_calls for x in regs),'acquisitions':sum(x[2].acquisition_calls for x in regs),'bundle_publications':sum(x[0].bundle_publications.publication_calls for x in regs),'waited_publications':sum(x[0].bundle_publications.waited_publications for x in regs)}
    raise ValueError(case_id)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--output',required=True);a=ap.parse_args();raw=CORPUS.read_bytes();rows=[]
    for c in json.loads(raw):
        obs=run_case(c['id']);passed=obs['observed']==c['expected'] and obs['loader_calls']==c['expected_loader_calls'];rows.append({**c,**obs,'passed':passed})
    report={'experiment':32,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'passed':sum(r['passed'] for r in rows),'pre_loader_nonexecution_cases':sum(r['expected_loader_calls']==0 and r['expected']=='failed' for r in rows),'loader_calls_in_nonexecution_cases':sum(r['loader_calls'] for r in rows if r['expected_loader_calls']==0 and r['expected']=='failed'),'expected_bundle_publications':5,'actual_bundle_publications':sum(r.get('bundle_publications',0) for r in rows),'hard_crash_cases':2,'expected_crash_exits':[93,94],'actual_crash_exits':[r.get('crash_exit') for r in rows if r['id'].startswith('hard_crash')],'model_calls':0,'results':rows}
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__':main()
