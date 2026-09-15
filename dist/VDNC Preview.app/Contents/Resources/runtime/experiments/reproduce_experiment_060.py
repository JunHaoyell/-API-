from __future__ import annotations
import argparse, json, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def run(cmd): print("运行：" + " ".join(cmd), flush=True); subprocess.run(cmd, cwd=ROOT, check=True)
def main():
    p=argparse.ArgumentParser(); p.add_argument("--full-regression",action="store_true"); p.add_argument("--allow-platform-download",action="store_true"); p.add_argument("--headless",action="store_true"); a=p.parse_args()
    out=ROOT/"reproduction-060"; out.mkdir(exist_ok=True); py=sys.executable
    cmd=[py,"-m","experiments.metamorphic_sentiment_live_probe","--output",str(out/"metamorphic-sentiment-live.json")]
    if a.allow_platform_download: cmd.append("--allow-platform-download")
    if a.headless: cmd.append("--headless")
    run(cmd); run([py,"-m","unittest","tests.test_metamorphic_sentiment"])
    if a.full_regression: run([py,"-m","unittest","discover","-s","tests","-q"])
    r=json.loads((out/"metamorphic-sentiment-live.json").read_text())["result"]; i=r["integration"]
    print(f"metamorphic={i['metamorphic_passed']}/{i['metamorphic_total']} relation_violation_rejected={i['relation_violation_control']['rejected']}")
if __name__=="__main__": main()
