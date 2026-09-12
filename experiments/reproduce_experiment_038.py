from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"reproduction-038"

def run(cmd):
    print("运行："+" ".join(cmd), flush=True); subprocess.run(cmd,check=True,cwd=ROOT)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--public",action="store_true",help="also run the real public BERT-Tiny + vocab resolver path (requires internet)"); args=ap.parse_args()
    OUT.mkdir(exist_ok=True); py=sys.executable
    legacy=OUT/"capability-resolver-legacy.json"; hardened=OUT/"capability-resolver-hardened.json"; enforcement=OUT/"capability-resolver-enforcement.json"
    run([py,"-m","experiments.capability_resolver_boundary","--mode","legacy","--output",str(legacy)])
    run([py,"-m","experiments.capability_resolver_boundary","--mode","hardened","--output",str(hardened)])
    run([py,"-m","experiments.capability_resolver_enforcement","--output",str(enforcement)])
    public=None
    if args.public:
        public=OUT/"public-capability-resolution.json"
        run([py,"-m","experiments.public_capability_resolution","--output",str(public)])
    run([py,"-m","unittest","discover","-s","tests"])
    l=json.loads(legacy.read_text()); h=json.loads(hardened.read_text()); e=json.loads(enforcement.read_text())
    print("\n关键指标对照：")
    print(f"- implementation-centric/naive resolver：{l['unsafe_passes']}/{l['adversarial']} 对抗场景违反解析不变量")
    print(f"- trust-aware capability resolver：{h['unsafe_passes']}/{h['adversarial']} 违反安全不变量；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(f"- 应在 loader 前失败的无候选场景实际 loader 调用：{e['loader_calls_in_pre_loader_failures']}")
    print(f"- 自动可信过滤：{e['trusted_filter_passed']}/{e['trusted_filter_cases']}")
    print(f"- 自动 implementation fallback：{e['fallback_successes']}/{e['fallback_cases']}")
    if public:
        p=json.loads(public.read_text()); print(f"- 公开 Transformer 抽象调用：selected={p['selected_implementation']}，HTTP={p['cold_http_requests']}，offline HTTP={p['offline_http_requests']}")
    print(f"\n结果目录：{OUT}")

if __name__=="__main__": main()
