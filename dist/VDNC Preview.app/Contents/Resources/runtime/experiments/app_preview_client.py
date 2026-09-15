from __future__ import annotations
import argparse,json,secrets
from vdnc_vm.app_ipc import LocalAppIPCClient
def main():
 p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--text",required=True);a=p.parse_args();c=LocalAppIPCClient(a.root)
 q=c.call("submit_intent",{"intent":{"type":"sentiment","text":a.text},"idempotency_key":secrets.token_hex(16)});r=c.call("run",{"task_id":q["task_id"]});print(json.dumps(r,ensure_ascii=False))
if __name__=="__main__":main()
