from __future__ import annotations
import argparse,json,os,tempfile,threading
from pathlib import Path
from experiments.capability_dataflow_fixture import composed_program,host_for,lease_for
from vdnc_vm.app_ipc import AppIPCError,LocalAppIPCClient,LocalAppIPCServer
from vdnc_vm.capability_dataflow import CapabilityDataflowVM

def vm_runner(program,checkpoint):
 checkpoint("resolving");a,b=lease_for("producer","a"),lease_for("consumer","b");checkpoint("executing")
 out=CapabilityDataflowVM(host_for(a,b,producer_provider="private.native",consumer_provider="private.managed")).run(program,{"producer":a,"consumer":b});checkpoint("verifying");return out

def run_probe(root:Path):
 with LocalAppIPCServer(root,vm_runner) as server:
  client=LocalAppIPCClient(root);queued=client.call("submit",{"program":composed_program().as_dict(),"idempotency_key":"probe"});done=client.call("run",{"task_id":queued["task_id"]})
  try:LocalAppIPCClient(root,token="0"*64).call("get",{"task_id":queued["task_id"]});wrong_token=False
  except AppIPCError:wrong_token=True
  try:LocalAppIPCServer(root,vm_runner);second_writer=False
  except AppIPCError:second_writer=True
  perms={"directory":oct(os.stat(root).st_mode&0o777),"token":oct(server.token_path.stat().st_mode&0o777),"socket":oct(server.socket_path.stat().st_mode&0o777)}
  cancelled_q=client.call("submit",{"program":composed_program().as_dict(),"idempotency_key":"cancel"});cancelled=client.call("cancel",{"task_id":cancelled_q["task_id"]})
 checks={"authenticated_verified_completion":done.get("state")=="completed" and done.get("result",{}).get("verified") is True,"wrong_token_rejected":wrong_token,"second_writer_rejected":second_writer,"owner_only_runtime_files":perms=={"directory":"0o700","token":"0o600","socket":"0o600"},"queued_cancel_has_no_result":cancelled.get("state")=="cancelled" and "result" not in cancelled,"public_result_route_blind":all(x not in json.dumps(done).lower() for x in ("provider","backend","model","opaque_handle","private.native","private.managed"))}
 return {"passed":all(checks.values()),"checks":checks,"passed_checks":sum(checks.values()),"total_checks":len(checks),"permissions":perms,"sample_completed":done,"sample_cancelled":cancelled}

def main():
 p=argparse.ArgumentParser();p.add_argument("--output",required=True);a=p.parse_args()
 with tempfile.TemporaryDirectory(prefix="vdnc-exp062-") as td:r=run_probe(Path(td))
 out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps({"experiment":62,"result":r},indent=2,ensure_ascii=False)+"\n");print(json.dumps({"experiment":62,"passed":r["passed"],"checks":f"{r['passed_checks']}/{r['total_checks']}"}))
 if not r["passed"]:raise SystemExit(1)
if __name__=="__main__":main()
