from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"reproduction-040"

def run(cmd):
    print("运行："+" ".join(cmd),flush=True); subprocess.run(cmd,check=True,cwd=ROOT)

def main():
    OUT.mkdir(exist_ok=True); py=sys.executable
    try:
        import psutil
        print(f"环境预检：psutil={psutil.__version__}，process RSS measurement=enabled")
    except Exception:
        print("环境预检：缺少 psutil；请运行 python3 -m pip install 'psutil>=5.9'")
        raise
    legacy=OUT/"runtime-budget-legacy.json"; hard=OUT/"runtime-budget-hardened.json"; enf=OUT/"runtime-budget-enforcement.json"
    run([py,"-m","experiments.runtime_budget_boundary","--mode","legacy","--output",str(legacy)])
    run([py,"-m","experiments.runtime_budget_boundary","--mode","hardened","--output",str(hard)])
    run([py,"-m","experiments.runtime_budget_enforcement","--output",str(enf)])
    run([py,"-m","unittest","discover","-s","tests"])
    l=json.loads(legacy.read_text()); h=json.loads(hard.read_text()); e=json.loads(enf.read_text())
    print("\n关键指标对照：")
    print(f"- 只信 signed ResourceProfile、不测实际执行：{l['unsafe_passes']}/{l['adversarial']} 资源预算对抗场景错误放行")
    print(f"- Signed Runtime Budget + local measurement：{h['unsafe_passes']}/{h['adversarial']} 错误放行；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(f"- 真实 process measurement：{e['real_measurement_passed']}/{e['real_measurement_cases']}")
    print(f"- 实际超预算阻断：{e['measured_budget_rejections']}/3")
    print(f"- 超预算 primary 自动 fallback：{e['automatic_budget_fallbacks']}/1")
    print(f"- measurement backend 不可用时实际 loader 调用：{e['measurement_unavailable_loader_calls']}")
    print(f"\n结果目录：{OUT}")
if __name__=="__main__": main()
