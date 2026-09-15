from __future__ import annotations
import tempfile,unittest
from pathlib import Path
from vdnc_vm.app_ipc import AppIPCError,LocalAppIPCClient,LocalAppIPCServer
from vdnc_vm.capability_dataflow import CapabilityDataflowVM
from vdnc_vm.preview_runtime import SentimentPreviewRuntime,compile_preview_intent
class PreviewRuntimeTests(unittest.TestCase):
 def test_intent_compiles_without_expected_answer(self):
  p=compile_preview_intent({"type":"sentiment","text":"excellent helpful feedback"});self.assertNotIn("equals",str(p.as_dict()));self.assertIn("one_of",str(p.as_dict()))
 def test_invalid_or_oversized_intent_rejected(self):
  for i in ({"type":"other","text":"x"},{"type":"sentiment","text":""},{"type":"sentiment","text":"x"*501},{"type":"sentiment","text":"x","extra":1}):
   with self.subTest(i=i),self.assertRaises(AppIPCError):compile_preview_intent(i)
 def test_signed_local_mlp_runs_unknown_label_program(self):
  with tempfile.TemporaryDirectory() as td:
   rt=SentimentPreviewRuntime(td);p=compile_preview_intent({"type":"sentiment","text":"excellent helpful feedback"});r=rt.run(p,lambda _p:None);self.assertEqual(r.output,"positive");self.assertTrue(r.verified)
 def test_submit_intent_over_authenticated_ipc(self):
  with tempfile.TemporaryDirectory() as td:
   rt=SentimentPreviewRuntime(td)
   with LocalAppIPCServer(td,rt.run,compile_preview_intent):
    c=LocalAppIPCClient(td);q=c.call("submit_intent",{"intent":{"type":"sentiment","text":"awful useless practice"},"idempotency_key":"one"});r=c.call("run",{"task_id":q["task_id"]});self.assertEqual(r["result"]["output"],"negative")
if __name__=="__main__":unittest.main()
