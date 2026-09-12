from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

from experiments.worker_io_fixture import (
    add_confined_candidate,
    budget,
    build_confined_registry,
    direct_step,
    explicit_task,
    payload,
)
from vdnc_vm.artifacts import ArtifactDescriptor
from vdnc_vm.isolated_workers import IsolatedWorkerError, IsolatedWorkerExecutor
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import NeuralCapabilityVM

ROOT=Path(__file__).resolve().parents[1]
CORPUS=ROOT/'benchmarks/worker-io-enforcement.json'
LOADER='vdnc.mmap-io-probe/v1'


def direct_env(root: Path, tag: str):
    store=PersistentArtifactStore(root/'cache')
    data=payload(tag,size_bytes=2*1024*1024)
    desc=ArtifactDescriptor.from_bytes(f'artifact:exp042:{tag}',data,role='model',media_type='application/octet-stream')
    store.install(desc,data)
    return store,desc,store.file_snapshot(desc),data


def run_case(cid: str) -> dict:
    with tempfile.TemporaryDirectory(prefix='vdnc-exp042-enf-') as tmp:
        root=Path(tmp)
        if cid=='full_vm_zero_copy':
            reg=build_confined_registry(root/'vm')
            _,desc,_,_=add_confined_candidate(reg,'impl.safe',artifact_payload=payload('full-vm',size_bytes=4*1024*1024))
            report=NeuralCapabilityVM(reg).run(explicit_task(reg,'impl.safe'))
            ok=(report.final_output==desc.sha256 and reg.isolated_worker_executor.copied_artifact_bytes==0 and reg.isolated_worker_executor.file_handoffs==1)
            return {'observed':'zero_copy' if ok else 'wrong','copied_artifact_bytes':reg.isolated_worker_executor.copied_artifact_bytes,'file_handoffs':reg.isolated_worker_executor.file_handoffs}

        store,desc,snap,data=direct_env(root,cid)
        executor=IsolatedWorkerExecutor()
        secret=root/'host-secret.txt'; secret.write_text('secret',encoding='utf-8')
        write_target=root/'host-write.txt'
        delete_target=root/'keep.txt'; delete_target.write_text('keep',encoding='utf-8')
        mkdir_target=root/'new-dir'
        actions={
            'host_read_denied':('read_path',secret),
            'host_write_denied':('write_path',write_target),
            'host_delete_denied':('delete_path',delete_target),
            'host_mkdir_denied':('mkdir_path',mkdir_target),
            'artifact_mutation_denied':('mutate_artifact',None),
            'network_denied':('network',None),
            'subprocess_denied':('subprocess',None),
            'private_scratch_allowed':('scratch',None),
        }
        if cid in actions:
            action,target=actions[cid]
            try:
                result=executor.execute(LOADER,(snap,),direct_step(action,None if target is None else str(target)),{},[],budget(),confine_io=True)
                return {'observed':'completed' if cid=='private_scratch_allowed' and str(result.output).startswith('sha256:') else 'allowed','copied_artifact_bytes':executor.copied_artifact_bytes,'file_handoffs':executor.file_handoffs}
            except IsolatedWorkerError as exc:
                return {'observed':'io_denied' if exc.status=='isolated_worker_io_denied' else f'failed:{exc.status}','status':exc.status,'copied_artifact_bytes':executor.copied_artifact_bytes,'file_handoffs':executor.file_handoffs}

        if cid=='handoff_swap_denied':
            path=Path(snap.path); replacement=root/'replacement.bin'; replacement.write_bytes(b'x'*len(data)); os.replace(replacement,path)
            try:
                executor.execute(LOADER,(snap,),direct_step('digest'),{},[],budget(),confine_io=True)
                return {'observed':'allowed'}
            except IsolatedWorkerError as exc:
                return {'observed':'identity_denied' if exc.status=='isolated_worker_artifact_identity_failed' else f'failed:{exc.status}','status':exc.status}

        if cid=='host_survives_denial':
            try:
                executor.execute(LOADER,(snap,),direct_step('read_path',str(secret)),{},[],budget(),confine_io=True)
            except IsolatedWorkerError as exc:
                if exc.status!='isolated_worker_io_denied': return {'observed':f'failed:{exc.status}'}
            result=executor.execute(LOADER,(snap,),direct_step('digest'),{},[],budget(),confine_io=True)
            return {'observed':'host_survived' if result.output==desc.sha256 else 'wrong','worker_starts':executor.starts,'file_handoffs':executor.file_handoffs,'copied_artifact_bytes':executor.copied_artifact_bytes}
        raise ValueError(cid)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--output',required=True); args=ap.parse_args(); raw=CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        observed=run_case(case['id']); rows.append({**case,**observed,'passed':observed['observed']==case['expected']})
    io_ids={'host_read_denied','host_write_denied','host_delete_denied','host_mkdir_denied','artifact_mutation_denied','network_denied','subprocess_denied'}
    report={
        'experiment':42,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'passed':sum(r['passed'] for r in rows),
        'io_denial_cases':len(io_ids),'io_denials_passed':sum(r['passed'] for r in rows if r['id'] in io_ids),
        'zero_copy_cases':1,'zero_copy_passed':sum(r['passed'] for r in rows if r['id']=='full_vm_zero_copy'),
        'scratch_positive_passed':sum(r['passed'] for r in rows if r['id']=='private_scratch_allowed'),
        'handoff_identity_passed':sum(r['passed'] for r in rows if r['id']=='handoff_swap_denied'),
        'host_survival_passed':sum(r['passed'] for r in rows if r['id']=='host_survives_denial'),
        'copied_artifact_bytes_in_full_vm':next((r.get('copied_artifact_bytes',-1) for r in rows if r['id']=='full_vm_zero_copy'),-1),
        'model_calls':0,'results':rows,
    }
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__': main()
