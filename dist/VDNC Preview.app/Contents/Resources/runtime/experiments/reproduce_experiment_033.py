from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'reproduction-033';OUT.mkdir(exist_ok=True)

def run(module,*args):
    cmd=[sys.executable,'-m',module,*args];print('运行：'+' '.join(cmd),flush=True);subprocess.run(cmd,cwd=ROOT,check=True)

def main():
    try:
        import cryptography  # noqa: F401
    except ImportError:
        raise SystemExit("Experiment 033 requires cryptography>=42. Install with: python3 -m pip install 'cryptography>=42'")
    run('experiments.publisher_identity_boundary','--mode','legacy','--output',str(OUT/'publisher-identity-legacy.json'))
    run('experiments.publisher_identity_boundary','--mode','hardened','--output',str(OUT/'publisher-identity-hardened.json'))
    run('experiments.publisher_identity_enforcement','--output',str(OUT/'publisher-identity-enforcement.json'))
    run('unittest','discover','-s','tests')
    legacy=json.loads((OUT/'publisher-identity-legacy.json').read_text());hard=json.loads((OUT/'publisher-identity-hardened.json').read_text());enf=json.loads((OUT/'publisher-identity-enforcement.json').read_text())
    print('\n关键指标对照：')
    print(f"- 仅内容身份、无 publisher authority：{legacy['unsafe_passes']}/8 publisher 对抗样例错误放行")
    print(f"- Ed25519 signed manifest chain：{hard['unsafe_passes']}/8 错误放行；{hard['false_rejects']}/2 正向控制误拒绝")
    print(f"- 运行时：{enf['passed']}/{enf['total']} 场景符合预期")
    print(f"- 应在 loader 前停止的场景实际 loader 调用：{enf['loader_calls_in_nonexecution_cases']}")
    print(f"- active cache 后撤销 publisher key 仍被阻断：{enf['revocation_after_cache_blocked']}/1")
    print(f"- 不可信 primary → 可信 fallback：{enf['fallback_successes']}/1")
    print(f"结果目录：{OUT}")
if __name__=='__main__':main()
