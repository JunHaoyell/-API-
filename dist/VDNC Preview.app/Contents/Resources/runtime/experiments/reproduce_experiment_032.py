from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'reproduction-032';OUT.mkdir(exist_ok=True)

def run(module,*args):
    cmd=[sys.executable,'-m',module,*args];print('运行：'+' '.join(cmd),flush=True);subprocess.run(cmd,cwd=ROOT,check=True)

def main():
    run('experiments.bundle_atomic_boundary','--mode','legacy','--output',str(OUT/'bundle-atomic-legacy.json'))
    run('experiments.bundle_atomic_boundary','--mode','hardened','--output',str(OUT/'bundle-atomic-hardened.json'))
    run('experiments.bundle_atomic_enforcement','--output',str(OUT/'bundle-atomic-enforcement.json'))
    run('unittest','discover','-s','tests')
    legacy=json.loads((OUT/'bundle-atomic-legacy.json').read_text());hard=json.loads((OUT/'bundle-atomic-hardened.json').read_text());enf=json.loads((OUT/'bundle-atomic-enforcement.json').read_text())
    print('\n关键指标对照：')
    print(f"- per-artifact/early-pointer baseline：{legacy['unsafe_passes']}/8 对抗场景违反 bundle 原子发布不变量")
    print(f"- bundle receipt + atomic active generation：{hard['unsafe_passes']}/8 违反安全不变量；{hard['false_rejects']}/2 正向控制误拒绝")
    print(f"- 运行时：{enf['passed']}/{enf['total']} 场景符合预期")
    print(f"- 应在 loader 前停止的场景实际 loader 调用：{enf['loader_calls_in_nonexecution_cases']}")
    print(f"- 硬崩溃退出：{enf['actual_crash_exits']}")
    print(f"结果目录：{OUT}")
if __name__=='__main__':main()
