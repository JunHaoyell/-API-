from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'reproduction-041'

def run(cmd):
    print('运行：'+' '.join(cmd),flush=True); subprocess.run(cmd,check=True,cwd=ROOT)

def main():
    OUT.mkdir(exist_ok=True); py=sys.executable
    try:
        import psutil
        print(f'环境预检：psutil={psutil.__version__}，fresh subprocess hard containment=enabled')
    except Exception:
        print("环境预检：缺少 psutil；请运行 python3 -m pip install 'psutil>=5.9'"); raise
    legacy=OUT/'isolated-worker-legacy.json'; hard=OUT/'isolated-worker-hardened.json'; enf=OUT/'isolated-worker-enforcement.json'
    run([py,'-m','experiments.isolated_worker_boundary','--mode','legacy','--output',str(legacy)])
    run([py,'-m','experiments.isolated_worker_boundary','--mode','hardened','--output',str(hard)])
    run([py,'-m','experiments.isolated_worker_enforcement','--output',str(enf)])
    run([py,'-m','unittest','discover','-s','tests'])
    l=json.loads(legacy.read_text()); h=json.loads(hard.read_text()); e=json.loads(enf.read_text())
    print('\n关键指标对照：')
    print(f"- 040 同进程/post-hoc 边界：{l['unsafe_passes']}/{l['adversarial']} containment 对抗场景违反隔离不变量")
    print(f"- fresh subprocess + parent hard kill：{h['unsafe_passes']}/{h['adversarial']} 违反隔离不变量；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(f"- memory/wall/CPU 硬限制：{e['hard_limit_passed']}/{e['hard_limit_cases']}")
    print(f"- crash/exception containment：{e['crash_containment_passed']}/{e['crash_containment_cases']}")
    print(f"- primary worker 失败后可信 fallback：{e['automatic_isolated_fallbacks']}/2")
    print(f"- worker 状态不污染 host：{e['parent_isolation_passed']}/1")
    print(f"- worker 被杀后 host 继续执行：{e['host_survival_passed']}/1")
    print(f"\n结果目录：{OUT}")
if __name__=='__main__': main()
