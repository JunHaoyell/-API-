from __future__ import annotations
import os,tempfile,threading,time,unittest
from pathlib import Path
from experiments.capability_dataflow_fixture import composed_program,host_for,lease_for
from vdnc_vm.app_ipc import AppIPCError,LocalAppIPCClient,LocalAppIPCServer
from vdnc_vm.capability_dataflow import CapabilityDataflowVM

def runner(program,checkpoint):
    checkpoint("resolving");a,b=lease_for("producer","a"),lease_for("consumer","b");checkpoint("executing")
    result=CapabilityDataflowVM(host_for(a,b,producer_provider="a",consumer_provider="b")).run(program,{"producer":a,"consumer":b});checkpoint("verifying");return result

class AppIPCTests(unittest.TestCase):
 def test_authenticated_submit_run_and_get(self):
  with tempfile.TemporaryDirectory() as td:
   with LocalAppIPCServer(td,runner):
    c=LocalAppIPCClient(td);q=c.call("submit",{"program":composed_program().as_dict(),"idempotency_key":"one"});self.assertEqual(q["state"],"queued")
    done=c.call("run",{"task_id":q["task_id"]});self.assertEqual(done["state"],"completed");self.assertTrue(done["result"]["verified"]);self.assertEqual(done,c.call("get",{"task_id":q["task_id"]}))
 def test_wrong_token_is_rejected(self):
  with tempfile.TemporaryDirectory() as td:
   with LocalAppIPCServer(td,runner):
    with self.assertRaisesRegex(AppIPCError,"authentication_failed"):LocalAppIPCClient(td,token="0"*64).call("get",{"task_id":"x"})
 def test_runtime_files_are_owner_only(self):
  with tempfile.TemporaryDirectory() as td:
   with LocalAppIPCServer(td,runner) as s:
    self.assertEqual(os.stat(td).st_mode&0o777,0o700);self.assertEqual(s.token_path.stat().st_mode&0o777,0o600);self.assertEqual(s.socket_path.stat().st_mode&0o777,0o600)
 def test_second_writer_is_rejected(self):
  with tempfile.TemporaryDirectory() as td:
   with LocalAppIPCServer(td,runner):
    with self.assertRaisesRegex(AppIPCError,"writer_already_active"):LocalAppIPCServer(td,runner)
 def test_queued_cancel_commits_no_result(self):
  with tempfile.TemporaryDirectory() as td:
   with LocalAppIPCServer(td,runner):
    c=LocalAppIPCClient(td);q=c.call("submit",{"program":composed_program().as_dict(),"idempotency_key":"one"});x=c.call("cancel",{"task_id":q["task_id"]});self.assertEqual(x["state"],"cancelled");self.assertNotIn("result",x)
 def test_running_cooperative_cancel_commits_no_result(self):
  entered=threading.Event();release=threading.Event()
  def slow(program,checkpoint):
   checkpoint("executing");entered.set();release.wait(3);checkpoint("verifying");return runner(program,lambda _p:None)
  with tempfile.TemporaryDirectory() as td:
   with LocalAppIPCServer(td,slow):
    c=LocalAppIPCClient(td);q=c.call("submit",{"program":composed_program().as_dict(),"idempotency_key":"one"});box={}
    t=threading.Thread(target=lambda:box.setdefault("result",LocalAppIPCClient(td).call("run",{"task_id":q["task_id"]})));t.start();self.assertTrue(entered.wait(2))
    pending=c.call("cancel",{"task_id":q["task_id"]});self.assertEqual(pending["state"],"running");release.set();t.join(4)
    self.assertEqual(box["result"]["state"],"cancelled");self.assertNotIn("result",box["result"])
if __name__=="__main__":unittest.main()
