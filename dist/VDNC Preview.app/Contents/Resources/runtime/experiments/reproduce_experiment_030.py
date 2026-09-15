from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; OUT=ROOT/'reproduction-030'
def run(*args):
    cmd=[sys.executable,*args]; print('运行：'+' '.join(cmd)); subprocess.run(cmd,cwd=ROOT,check=True)
def load(name): return json.loads((OUT/name).read_text('utf-8'))
def main():
    OUT.mkdir(exist_ok=True)
    run('-m','experiments.http_range_boundary','--mode','legacy','--output',str(OUT/'http-range-legacy.json'))
    run('-m','experiments.http_range_boundary','--mode','hardened','--output',str(OUT/'http-range-hardened.json'))
    run('-m','experiments.http_range_enforcement','--output',str(OUT/'http-range-enforcement.json'))
    run('-m','unittest','discover','-s','tests')
    legacy=load('http-range-legacy.json'); hard=load('http-range-hardened.json'); enf=load('http-range-enforcement.json')
    print('\n关键指标对照：')
    print(f"- naive HTTP Range/ETag 续传：{legacy['unsafe_passes']}/{legacy['adversarial']} 对抗场景违反传输安全不变量")
    print(f"- HTTP metadata + chunk/content identity enforcement：{hard['unsafe_passes']}/{hard['adversarial']} 违反安全不变量；{hard['false_rejects']}/{hard['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enf['passed']}/{enf['total']} 场景符合预期")
    print(f"- 不应执行 loader 的场景实际 loader 调用：{enf['loader_calls_in_nonexecution_cases']}")
    print(f"- HTTP 请求次数：{enf['actual_http_requests']}/{enf['expected_http_requests']}")
    print(f"- atomic commit 次数：{enf['actual_commits']}/{enf['expected_commits']}")
    print(f"\n结果目录：{OUT}")
if __name__=='__main__': main()
