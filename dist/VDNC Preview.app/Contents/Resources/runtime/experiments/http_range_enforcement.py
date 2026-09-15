from __future__ import annotations
import argparse, hashlib, json, tempfile
from pathlib import Path
from typing import Any
from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from vdnc_vm.acquisition import ArtifactChunkPlan
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram
ROOT=Path(__file__).resolve().parents[1]; CORPUS=ROOT/'benchmarks/http-range-enforcement.json'

def payload(out='2'): return json.dumps({'program_version':'vdnc.json-output/v1','output':out},sort_keys=True,separators=(',',':')).encode()
def program(impl):
    return TaskProgram.from_dict({'goal':'HTTP transport enforcement','final_step':'probe','steps':[{'id':'probe','capability':'candidate','fallback_capabilities':[],'capability_contract':MATH_CONTRACT.as_dict(),'capability_manifest':BUILTIN_MANIFESTS['tool.math'].as_dict(),'implementation_manifests':[impl.as_dict()],'input':{'expression':'1+1'},'max_attempts':1,'acceptance':[{'type':'equals','value':'2'}]}]})
def ranged(p,o,etag='"v1"'):
    b=p[o:]; h={'Content-Range':f'bytes {o}-{len(p)-1}/{len(p)}','Content-Length':str(len(b))}
    if etag is not None:h['ETag']=etag
    return ResponseSpec(206,b,h)

def run_case(case_id:str)->dict[str,Any]:
    good=payload(); bad=payload('9')
    with tempfile.TemporaryDirectory(prefix='vdnc-exp030-') as root:
        registry=CapabilityRegistry(); impl=registry.register_artifact_implementation('candidate',artifact_id='artifact:http-runtime',payload=good,loader_id='vdnc.json-output/v1',contract=MATH_CONTRACT,capability_id='tool.math'); d=impl.artifacts[0]; plan=ArtifactChunkPlan.from_bytes(d,good,chunk_size=8)
        store=PersistentArtifactStore(root)
        # Move the registered committed bytes into the persistent store only for cache-hit case.
        if case_id=='valid_cache_skips_http': store.install(d,good)
        src=HttpArtifactSourceRegistry(read_size=4)
        def behavior(i,path,h):
            if case_id=='initial_200_executes': return ResponseSpec(200,good,{'ETag':'"v1"'})
            if case_id=='persistent_resume_206_executes': return ranged(good,8,'"v1"')
            if case_id=='range_ignored_blocks': return ResponseSpec(200,good,{'ETag':'"v1"'})
            if case_id=='etag_change_blocks': return ranged(good,8,'"v2"')
            if case_id=='same_etag_wrong_bytes_blocks': return ranged(bad,8,'"v1"')
            if case_id=='content_encoding_blocks': return ResponseSpec(200,good,{'Content-Encoding':'gzip','ETag':'"v1"'})
            if case_id=='redirect_correct_content_executes':
                if path=='/artifact': return ResponseSpec(302,b'',{'Location':'/mirror'})
                return ResponseSpec(200,good,{'ETag':'"mirror-v1"'})
            if case_id=='valid_cache_skips_http': return ResponseSpec(500,b'')
            raise ValueError(case_id)
        server=LocalHTTPFixture(behavior)
        with server:
            src.register_url('s',server.url('/artifact'))
            acq=VerifiedHttpArtifactAcquirer(store,src); acq.bind_resumable(d,'s',plan)
            registry.artifacts=store; registry.artifact_sources=src; registry.artifact_acquirer=acq
            if case_id in {'persistent_resume_206_executes','range_ignored_blocks','etag_change_blocks','same_etag_wrong_bytes_blocks'}:
                key=store.begin_resume(d,plan.digest); store.append_resume_chunk(key,good[:8]); store.set_resume_transport_metadata(key,{'strong_etag':'"v1"'})
            try:
                report=NeuralCapabilityVM(registry).run(program(impl)); outcome='completed'; output=report.final_output
            except ExecutionFailed as exc:
                outcome=exc.status; output=None
            return {'outcome':outcome,'output':output,'loader_calls':registry.artifact_loaders.execution_calls,'requests':src.open_calls,'commits':acq.commits,'offsets':list(src.requested_offsets),'if_ranges':list(src.requested_if_ranges),'http_protocol_failures':acq.http_protocol_failures,'server_requests':len(server.requests),'resume_entries':store.resume_entries()}

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--output',required=True);a=ap.parse_args();raw=CORPUS.read_bytes();rows=[]
    for c in json.loads(raw):
        o=run_case(c['id']); passed=(o['outcome']==c['expected_outcome'] and o['loader_calls']==c['expected_loader_calls'] and o['requests']==c['expected_requests'] and o['commits']==c['expected_commits'] and o['offsets']==c['expected_offsets'] and o['if_ranges']==c['expected_if_ranges']);rows.append({**c,**o,'passed':passed})
    rejected=[r for r in rows if r['expected_loader_calls']==0]
    report={'experiment':30,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'passed':sum(r['passed'] for r in rows),'pre_loader_nonexecution_cases':len(rejected),'loader_calls_in_nonexecution_cases':sum(r['loader_calls'] for r in rejected),'expected_http_requests':sum(r['expected_requests'] for r in rows),'actual_http_requests':sum(r['requests'] for r in rows),'expected_commits':sum(r['expected_commits'] for r in rows),'actual_commits':sum(r['commits'] for r in rows),'model_calls':0,'results':rows}
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__':main()
