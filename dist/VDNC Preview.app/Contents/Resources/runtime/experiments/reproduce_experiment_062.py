from __future__ import annotations
import argparse,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def run(c):print("运行："+" ".join(c),flush=True);subprocess.run(c,cwd=ROOT,check=True)
def main():
 p=argparse.ArgumentParser();p.add_argument("--full-regression",action="store_true");a=p.parse_args();py=sys.executable;out=ROOT/"reproduction-062";out.mkdir(exist_ok=True)
 run([py,"-m","experiments.app_ipc_probe","--output",str(out/"app-ipc.json")]);run([py,"-m","unittest","tests.test_app_sessions","tests.test_app_ipc"])
 if a.full_regression:run([py,"-m","unittest","discover","-s","tests","-q"])
if __name__=="__main__":main()
