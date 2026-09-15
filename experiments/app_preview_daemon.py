from __future__ import annotations
import argparse,os,signal,threading,time
from vdnc_vm.app_ipc import LocalAppIPCServer
from vdnc_vm.preview_runtime import SentimentPreviewRuntime,compile_preview_intent
def main():
 p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--parent-pid",type=int);a=p.parse_args();runtime=SentimentPreviewRuntime(a.root);stop=threading.Event()
 signal.signal(signal.SIGTERM,lambda *_:stop.set());signal.signal(signal.SIGINT,lambda *_:stop.set())
 if a.parent_pid:
  def monitor_parent():
   while not stop.wait(.2):
    if os.getppid()!=a.parent_pid:stop.set();return
    try:os.kill(a.parent_pid,0)
    except ProcessLookupError:stop.set();return
  threading.Thread(target=monitor_parent,daemon=True).start()
 with LocalAppIPCServer(a.root,runtime.run,compile_preview_intent):
  print("VDNC_PREVIEW_READY",flush=True);stop.wait()
if __name__=="__main__":main()
