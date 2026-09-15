from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'reproduction-042'

def run(cmd):
    print('运行：'+' '.join(cmd),flush=True); subprocess.run(cmd,check=True,cwd=ROOT)

def main():
    OUT.mkdir(exist_ok=True); py=sys.executable
    try:
        import psutil
        print(f'环境预检：psutil={psutil.__version__}，file-backed handoff=enabled，Python audit I/O confinement=enabled')
    except Exception:
        print("环境预检：缺少 psutil；请运行 python3 -m pip install 'psutil>=5.9'"); raise
    legacy=OUT/'worker-io-legacy.json'; hard=OUT/'worker-io-hardened.json'; enf=OUT/'worker-io-enforcement.json'
    run([py,'-m','experiments.worker_io_boundary','--mode','legacy','--output',str(legacy)])
    run([py,'-m','experiments.worker_io_boundary','--mode','hardened','--output',str(hard)])
    run([py,'-m','experiments.worker_io_enforcement','--output',str(enf)])
    run([py,'-m','unittest','discover','-s','tests'])
    l=json.loads(legacy.read_text()); h=json.loads(hard.read_text()); e=json.loads(enf.read_text())
    print('\n关键指标对照：')
    print(f"- 041 worker handoff / unrestricted Python I/O：{l['unsafe_passes']}/{l['adversarial']} 对抗场景违反 042 不变量")
    print(f"- file-backed zero-copy + confined worker：{h['unsafe_passes']}/{h['adversarial']} 违反 042 不变量；{h['false_rejects']}/{h['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{e['passed']}/{e['total']} 场景符合预期")
    print(f"- arbitrary file/network/subprocess I/O 阻断：{e['io_denials_passed']}/{e['io_denial_cases']}")
    print(f"- full VM artifact copy bytes：{e['copied_artifact_bytes_in_full_vm']}")
    print(f"- mmap zero-copy：{e['zero_copy_passed']}/1；private scratch：{e['scratch_positive_passed']}/1")
    print(f"- handoff inode/digest replacement 阻断：{e['handoff_identity_passed']}/1")
    print(f"- I/O denial 后 host 继续执行：{e['host_survival_passed']}/1")
    print(f'\n结果目录：{OUT}')
if __name__=='__main__': main()
