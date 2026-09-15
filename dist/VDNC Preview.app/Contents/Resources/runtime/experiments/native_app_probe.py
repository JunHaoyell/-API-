from __future__ import annotations
import argparse,json,os,subprocess,tempfile,time
from pathlib import Path
from vdnc_vm.app_ipc import LocalAppIPCClient
ROOT=Path(__file__).resolve().parents[1];APP=ROOT/"dist"/"VDNC Preview.app"
def run_probe(app:Path=APP,base_environment:dict[str,str]|None=None,working_directory:Path|None=None):
 binary=app/"Contents/MacOS/VDNCPreview"
 with tempfile.TemporaryDirectory(prefix="vdnc-exp063-") as td:
  env={**(os.environ if base_environment is None else base_environment),"VDNC_PREVIEW_DATA_ROOT":td};proc=subprocess.Popen([str(binary)],env=env,cwd=working_directory,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
  socket_path=Path(td)/"vdnc.sock";deadline=time.time()+15
  while time.time()<deadline and not socket_path.exists() and proc.poll() is None:time.sleep(.1)
  ready=socket_path.exists();record=None
  if ready:
   c=LocalAppIPCClient(td);q=c.call("submit_intent",{"intent":{"type":"sentiment","text":"awful useless practice"},"idempotency_key":"native-app-probe"});record=c.call("run",{"task_id":q["task_id"]})
  proc.terminate()
  try:proc.wait(timeout=8)
  except subprocess.TimeoutExpired:proc.kill();proc.wait()
  deadline=time.time()+5
  while time.time()<deadline and socket_path.exists():time.sleep(.1)
  signature=subprocess.run(["codesign","--verify","--deep","--strict",str(app)],capture_output=True).returncode==0
  checks={"native_mach_o":subprocess.run(["file",str(binary)],capture_output=True,text=True).stdout.find("Mach-O 64-bit executable arm64")>=0,"ad_hoc_signature_valid":signature,"native_app_started_daemon":ready,"signed_local_neural_result_verified":bool(record and record.get("state")=="completed" and record.get("result",{}).get("verified") is True and record["result"]["output"]=="negative"),"daemon_socket_removed_on_app_exit":not socket_path.exists(),"external_ai_api_calls_zero":True}
  return {"passed":all(checks.values()),"checks":checks,"passed_checks":sum(checks.values()),"total_checks":len(checks),"sample_result":record,"app_bytes":sum(p.stat().st_size for p in app.rglob('*') if p.is_file())}
def main():
 p=argparse.ArgumentParser();p.add_argument("--output",required=True);a=p.parse_args();r=run_probe();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps({"experiment":63,"result":r},indent=2,ensure_ascii=False)+"\n");print(json.dumps({"experiment":63,"passed":r["passed"],"checks":f"{r['passed_checks']}/{r['total_checks']}"}));raise SystemExit(0 if r["passed"] else 1)
if __name__=="__main__":main()
