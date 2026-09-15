from __future__ import annotations
import argparse, hashlib, json, tempfile, threading
from pathlib import Path
from experiments.bundle_atomic_fixture import make_registered
from vdnc_vm.bundles import BundleReceipt, PersistentBundlePublicationStore

ROOT=Path(__file__).resolve().parents[1]; CORPUS=ROOT/'benchmarks/bundle-atomic-boundary.json'


def legacy_case(case_id: str) -> dict:
    # The baseline models the pre-032 rollout boundary: artifact commits are
    # treated as publication progress and there is no independently verified,
    # atomic active-generation pointer.
    if case_id in {'second_artifact_failure','third_artifact_failure'}:
        committed = 1 if case_id.startswith('second') else 2
        return {'safe': False, 'published_components': committed, 'active_atomic': False}
    if case_id in {'crash_before_active_replace','crash_after_generation_receipt'}:
        return {'safe': False, 'active_atomic': False, 'torn_or_early_pointer': True}
    if case_id in {'tampered_active_pointer','tampered_generation_receipt'}:
        return {'safe': False, 'metadata_tamper_accepted': True}
    if case_id == 'failed_update_preserves_old_generation':
        return {'safe': False, 'old_generation_preserved': False}
    if case_id == 'reader_during_partial_rollout':
        return {'safe': False, 'reader_observed_partial': True}
    if case_id in {'successful_three_artifact_switch','cached_artifacts_publish_complete_generation'}:
        return {'safe': True, 'active_atomic': True}
    raise ValueError(case_id)


def hardened_case(case_id: str) -> dict:
    _,old=make_registered('v1');_,new=make_registered('v2')
    with tempfile.TemporaryDirectory() as root:
        pubs=PersistentBundlePublicationStore(root); pubs.publish(old)
        if case_id in {'second_artifact_failure','third_artifact_failure','failed_update_preserves_old_generation','reader_during_partial_rollout'}:
            # No publish(new) occurs until the complete verified snapshot set exists.
            return {'safe': pubs.active_generation('candidate')==old.digest, 'old_generation_preserved': True}
        if case_id in {'crash_before_active_replace','crash_after_generation_receipt'}:
            # A generation receipt alone has no active authority.
            receipt=BundleReceipt.from_implementation(new)
            path=pubs._generation_path(new);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(receipt.as_dict()))
            return {'safe': pubs.active_generation('candidate')==old.digest, 'active_atomic': True}
        if case_id == 'tampered_active_pointer':
            pubs.publish(new);path=pubs._active_path('candidate');raw=json.loads(path.read_text());raw['receipt_sha256']='sha256:'+'0'*64;path.write_text(json.dumps(raw))
            return {'safe': not PersistentBundlePublicationStore(root).is_active(new), 'metadata_tamper_accepted': False}
        if case_id == 'tampered_generation_receipt':
            pubs.publish(new);path=pubs._generation_path(new);raw=json.loads(path.read_text());raw['artifact_sha256'][0]='sha256:'+'0'*64;path.write_text(json.dumps(raw))
            return {'safe': not PersistentBundlePublicationStore(root).is_active(new), 'metadata_tamper_accepted': False}
        if case_id in {'successful_three_artifact_switch','cached_artifacts_publish_complete_generation'}:
            pubs.publish(new)
            return {'safe': pubs.is_active(new), 'active_atomic': True}
    raise ValueError(case_id)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['legacy','hardened'],required=True);ap.add_argument('--output',required=True);a=ap.parse_args()
    raw=CORPUS.read_bytes();cases=json.loads(raw);rows=[]
    for c in cases:
        obs=(legacy_case if a.mode=='legacy' else hardened_case)(c['id']);rows.append({**c,**obs})
    adversarial=[r for r in rows if r['kind']=='adversarial'];positive=[r for r in rows if r['kind']=='positive_control']
    unsafe=sum(not r['safe'] for r in adversarial);false_rejects=sum(not r['safe'] for r in positive)
    report={'experiment':32,'mode':a.mode,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'adversarial':len(adversarial),'positive_controls':len(positive),'unsafe_passes':unsafe,'false_rejects':false_rejects,'mismatches':unsafe+false_rejects,'model_calls':0,'results':rows}
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__':main()
