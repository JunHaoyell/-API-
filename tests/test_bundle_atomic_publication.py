from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from vdnc_vm.acquisition import ArtifactSourceRegistry, VerifiedArtifactAcquirer
from vdnc_vm.bundles import BundleReceipt, PersistentBundlePublicationStore
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.persistent_store import PersistentArtifactStore
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram

ROOT = Path(__file__).resolve().parents[1]


def program_payload(output: str) -> bytes:
    return json.dumps({"program_version":"vdnc.bundle-json/v1","output":output},sort_keys=True,separators=(",",":")).encode()


def bundle_parts(tag: str, output: str = "2"):
    return [
        ("artifact:bundle:01-program", program_payload(output), "program", "application/vnd.vdnc.bundle+json"),
        ("artifact:bundle:02-tokenizer", f"tokenizer:{tag}".encode(), "tokenizer", "application/json"),
        ("artifact:bundle:03-config", f"config:{tag}".encode(), "config", "application/json"),
    ]


def registered(tag: str, output: str = "2"):
    reg = CapabilityRegistry()
    impl = reg.register_artifact_bundle_implementation(
        "candidate", artifacts=bundle_parts(tag, output), loader_id="vdnc.bundle-json/v1",
        contract=MATH_CONTRACT, capability_id="tool.math"
    )
    return reg, impl


def task(impl):
    return TaskProgram.from_dict({
        "goal":"bundle transaction","final_step":"probe","steps":[{
            "id":"probe","capability":"candidate","capability_contract":MATH_CONTRACT.as_dict(),
            "capability_manifest":reg_manifest().as_dict(),"implementation_manifests":[impl.as_dict()],
            "input":{"expression":"1+1"},"max_attempts":1,
            "acceptance":[{"type":"equals","value":"2"}],
        }]
    })


def reg_manifest():
    r=CapabilityRegistry(); r.register("x",lambda *_:"2",MATH_CONTRACT,capability_id="tool.math")
    return r.manifests["x"]


def wire(reg, impl, root, payloads, broken_id: str | None = None):
    store=PersistentArtifactStore(root); sources=ArtifactSourceRegistry(); acq=VerifiedArtifactAcquirer(store,sources)
    for d in impl.artifacts:
        sid="src:"+d.artifact_id
        payload=payloads[d.artifact_id]
        if d.artifact_id == broken_id:
            def bad(p=payload):
                yield p[:max(1,len(p)//2)]
                raise RuntimeError("link lost")
            sources.register(sid,bad)
        else:
            sources.register_bytes(sid,payload,chunk_size=5)
        acq.bind(d,sid)
    reg.artifacts=store; reg.artifact_sources=sources; reg.artifact_acquirer=acq
    reg.bundle_publications=PersistentBundlePublicationStore(root)
    return store,acq


class BundleAtomicPublicationTests(unittest.TestCase):
    def test_three_artifact_bundle_publishes_once_then_executes(self):
        reg,impl=registered("v2"); payloads={i: p for i,p,_,_ in bundle_parts("v2")}
        with tempfile.TemporaryDirectory() as root:
            store,acq=wire(reg,impl,root,payloads)
            out=NeuralCapabilityVM(reg).run(task(impl)).final_output
            self.assertEqual(out,"2"); self.assertEqual(acq.commits,3)
            self.assertEqual(reg.bundle_publications.publication_calls,1)
            self.assertEqual(reg.bundle_publications.active_generation("candidate"),impl.digest)
            self.assertEqual(reg.artifact_loaders.execution_calls,1)

    def test_second_run_reuses_active_generation_and_cache(self):
        reg,impl=registered("v2"); payloads={i:p for i,p,_,_ in bundle_parts("v2")}
        with tempfile.TemporaryDirectory() as root:
            _,acq=wire(reg,impl,root,payloads)
            vm=NeuralCapabilityVM(reg); self.assertEqual(vm.run(task(impl)).final_output,"2")
            calls=acq.acquisition_calls; pubs=reg.bundle_publications.publication_calls
            self.assertEqual(vm.run(task(impl)).final_output,"2")
            self.assertEqual(acq.acquisition_calls,calls); self.assertEqual(reg.bundle_publications.publication_calls,pubs)
            self.assertGreaterEqual(reg.bundle_publications.active_reuses,1)

    def test_failed_late_artifact_does_not_publish_partial_generation(self):
        old_reg,old=registered("v1"); new_reg,new=registered("v2")
        old_payloads={i:p for i,p,_,_ in bundle_parts("v1")}; new_payloads={i:p for i,p,_,_ in bundle_parts("v2")}
        with tempfile.TemporaryDirectory() as root:
            store=PersistentArtifactStore(root)
            for d in old.artifacts: store.install(d,old_payloads[d.artifact_id])
            pubs=PersistentBundlePublicationStore(root); pubs.publish(old)
            _,acq=wire(new_reg,new,root,new_payloads,broken_id="artifact:bundle:02-tokenizer")
            before=new_reg.artifact_loaders.execution_calls
            with self.assertRaises(ExecutionFailed): NeuralCapabilityVM(new_reg).run(task(new))
            self.assertEqual(new_reg.artifact_loaders.execution_calls,before)
            self.assertEqual(new_reg.bundle_publications.active_generation("candidate"),old.digest)
            # At least the first sorted artifact may be reusable cache, but it is not an active bundle.
            self.assertNotEqual(new_reg.bundle_publications.active_generation("candidate"),new.digest)

    def test_retry_after_partial_cache_can_publish_without_re_downloading_cached_artifacts(self):
        reg,impl=registered("v2"); payloads={i:p for i,p,_,_ in bundle_parts("v2")}
        with tempfile.TemporaryDirectory() as root:
            _,acq=wire(reg,impl,root,payloads,broken_id="artifact:bundle:02-tokenizer")
            with self.assertRaises(ExecutionFailed): NeuralCapabilityVM(reg).run(task(impl))
            first=acq.acquisition_calls
            # Rebind the failed source to a working registry/acquirer while preserving cache.
            sources=ArtifactSourceRegistry(); acq2=VerifiedArtifactAcquirer(reg.artifacts,sources)
            for d in impl.artifacts:
                sid="retry:"+d.artifact_id; sources.register_bytes(sid,payloads[d.artifact_id],chunk_size=4); acq2.bind(d,sid)
            reg.artifact_sources=sources; reg.artifact_acquirer=acq2
            self.assertEqual(NeuralCapabilityVM(reg).run(task(impl)).final_output,"2")
            self.assertLess(acq2.acquisition_calls,3)
            self.assertEqual(reg.bundle_publications.active_generation("candidate"),impl.digest)

    def test_tampered_active_pointer_is_not_authority(self):
        reg,impl=registered("v2")
        with tempfile.TemporaryDirectory() as root:
            pubs=PersistentBundlePublicationStore(root); pubs.publish(impl)
            path=pubs._active_path("candidate"); raw=json.loads(path.read_text())
            raw["receipt_sha256"]="sha256:"+"0"*64; path.write_text(json.dumps(raw))
            self.assertFalse(PersistentBundlePublicationStore(root).is_active(impl))

    def test_tampered_generation_receipt_is_not_authority(self):
        reg,impl=registered("v2")
        with tempfile.TemporaryDirectory() as root:
            pubs=PersistentBundlePublicationStore(root); pubs.publish(impl)
            path=pubs._generation_path(impl); raw=json.loads(path.read_text()); raw["artifact_sha256"][0]="sha256:"+"0"*64
            path.write_text(json.dumps(raw))
            self.assertFalse(PersistentBundlePublicationStore(root).is_active(impl))

    def test_receipt_digest_binds_complete_artifact_set(self):
        _,a=registered("v1"); _,b=registered("v2")
        self.assertNotEqual(a.digest,b.digest); self.assertNotEqual(BundleReceipt.from_implementation(a).digest,BundleReceipt.from_implementation(b).digest)

    def test_bundle_lock_serializes_same_implementation_publication(self):
        _,impl=registered("v2")
        with tempfile.TemporaryDirectory() as root:
            pubs=PersistentBundlePublicationStore(root); entered=[]; gate=threading.Barrier(2)
            def run():
                gate.wait()
                with pubs.hold(impl) as lease: entered.append(lease.waited)
            ts=[threading.Thread(target=run) for _ in range(2)]
            for t in ts:t.start()
            for t in ts:t.join(2)
            self.assertEqual(len(entered),2)

    def test_crash_before_active_replace_preserves_old_generation(self):
        _,old=registered("v1"); _,new=registered("v2")
        with tempfile.TemporaryDirectory() as root:
            PersistentBundlePublicationStore(root).publish(old)
            cmd=[sys.executable,"-m","experiments.bundle_publication_crash_worker","--root",root,"--tag","v2","--point","bundle_active:after_temp_fsync","--exit","93"]
            p=subprocess.run(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=5)
            self.assertEqual(p.returncode,93,p.stderr)
            reopened=PersistentBundlePublicationStore(root)
            self.assertEqual(reopened.active_generation("candidate"),old.digest)
            self.assertFalse(reopened.is_active(new))

    def test_crash_after_active_replace_exposes_complete_new_generation(self):
        _,old=registered("v1"); _,new=registered("v2")
        with tempfile.TemporaryDirectory() as root:
            PersistentBundlePublicationStore(root).publish(old)
            cmd=[sys.executable,"-m","experiments.bundle_publication_crash_worker","--root",root,"--tag","v2","--point","bundle_active:after_replace","--exit","94"]
            p=subprocess.run(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=5)
            self.assertEqual(p.returncode,94,p.stderr)
            reopened=PersistentBundlePublicationStore(root)
            self.assertEqual(reopened.active_generation("candidate"),new.digest)
            self.assertTrue(reopened.is_active(new))


if __name__ == '__main__': unittest.main()
