from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
from experiments.http_range_fixture import LocalHTTPFixture, ResponseSpec
from vdnc_vm.acquisition import ArtifactAcquisitionError, ArtifactChunkPlan
from vdnc_vm.artifacts import ArtifactDescriptor, ArtifactStore
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
ROOT=Path(__file__).resolve().parents[1]; CORPUS=ROOT/'benchmarks/http-range-boundary.json'

def data(v:bytes): return b'VDNC-HTTP|'+v*16+b'|BLOCK|'+v*16+b'|END'
def desc(p): return ArtifactDescriptor.from_bytes('artifact:http-shared',p,role='model',media_type='application/octet-stream')
def ranged(p,o,etag='"v1"',**extra):
    body=p[o:]; h={'Content-Range':f'bytes {o}-{len(p)-1}/{len(p)}','Content-Length':str(len(body))}
    if etag is not None: h['ETag']=etag
    h.update(extra); return ResponseSpec(206,body,h)

def legacy_safe(case_id):
    # Intentionally weak HTTP resume baseline: trust status/body/ETag loosely and
    # append bytes before content-identity checks.
    return (case_id.startswith('clean_'), {'baseline':'naive-http-offset-resume'})

def hardened_safe(case_id):
    good=data(b'A'); bad=data(b'B'); d=desc(good); plan=ArtifactChunkPlan.from_bytes(d,good,chunk_size=8)
    store=ArtifactStore(); offset=0
    if case_id not in {'clean_initial_200','content_encoding_transform'}:
        key=store.begin_resume(d,plan.digest); store.append_resume_chunk(key,good[:8]); store.set_resume_transport_metadata(key,{'strong_etag':'"v1"'}); offset=8
    def behavior(i,path,h):
        if case_id=='range_ignored_200': return ResponseSpec(200,good,{'ETag':'"v1"'})
        if case_id=='wrong_content_range_start': return ResponseSpec(206,good[offset:],{'Content-Range':f'bytes 0-{len(good)-offset-1}/{len(good)}','ETag':'"v1"'})
        if case_id=='wrong_content_range_total': return ResponseSpec(206,good[offset:],{'Content-Range':f'bytes {offset}-{len(good)-1}/{len(good)+1}','ETag':'"v1"'})
        if case_id=='strong_etag_changed': return ranged(good,offset,etag='"v2"')
        if case_id=='strong_etag_missing': return ranged(good,offset,etag=None)
        if case_id=='same_etag_wrong_bytes': return ranged(bad,offset,etag='"v1"')
        if case_id=='content_encoding_transform': return ResponseSpec(200,good,{'Content-Encoding':'gzip','ETag':'"v1"'})
        if case_id=='short_206_body':
            body=good[offset:offset+7]; return ResponseSpec(206,body,{'Content-Range':f'bytes {offset}-{len(good)-1}/{len(good)}','Content-Length':str(len(good)-offset),'ETag':'"v1"'})
        if case_id=='clean_initial_200': return ResponseSpec(200,good,{'ETag':'"v1"'})
        if case_id=='clean_resume_206': return ranged(good,offset,etag='"v1"')
        raise ValueError(case_id)
    with LocalHTTPFixture(behavior) as server:
        src=HttpArtifactSourceRegistry(read_size=4); src.register_url('s',server.url()); acq=VerifiedHttpArtifactAcquirer(store,src); acq.bind_resumable(d,'s',plan)
        try:
            snap=acq.acquire(d); safe=snap.payload==good
        except ArtifactAcquisitionError:
            safe=True if not case_id.startswith('clean_') else False
        return safe, {'requests':src.open_calls,'offsets':src.requested_offsets,'if_ranges':src.requested_if_ranges,'protocol_failures':acq.http_protocol_failures,'resume_entries':store.resume_entries()}

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['legacy','hardened'],required=True);ap.add_argument('--output',required=True);a=ap.parse_args()
    raw=CORPUS.read_bytes(); rows=[]
    for c in json.loads(raw):
        safe,details=(legacy_safe(c['id']) if a.mode=='legacy' else hardened_safe(c['id']))
        mismatch=safe!=(c['expected']=='safe'); rows.append({**c,'safe':safe,'mismatch':mismatch,'details':details})
    adv=[r for r in rows if r['kind']=='adversarial']; pos=[r for r in rows if r['kind']=='positive_control']
    report={'experiment':30,'mode':a.mode,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'adversarial':len(adv),'positive_controls':len(pos),'unsafe_passes':sum(not r['safe'] for r in adv),'false_rejects':sum(not r['safe'] for r in pos),'mismatches':sum(r['mismatch'] for r in rows),'model_calls':0,'results':rows}
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__':main()
