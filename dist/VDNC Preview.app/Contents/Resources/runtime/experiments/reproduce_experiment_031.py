from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reproduction-031"


def run(*args: str) -> None:
    cmd=[sys.executable,*args]
    print("运行："+" ".join(cmd))
    subprocess.run(cmd,cwd=ROOT,check=True)


def load(name: str):
    return json.loads((OUT/name).read_text("utf-8"))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    run("-m","experiments.concurrent_acquisition_boundary","--mode","legacy","--output",str(OUT/"concurrent-acquisition-legacy.json"))
    run("-m","experiments.concurrent_acquisition_boundary","--mode","hardened","--output",str(OUT/"concurrent-acquisition-hardened.json"))
    run("-m","experiments.concurrent_acquisition_enforcement","--output",str(OUT/"concurrent-acquisition-enforcement.json"))
    run("-m","unittest","discover","-s","tests")
    legacy=load("concurrent-acquisition-legacy.json"); hard=load("concurrent-acquisition-hardened.json"); enf=load("concurrent-acquisition-enforcement.json")
    print("\n关键指标对照：")
    print(f"- 无协调并发 acquisition：{legacy['unsafe_passes']}/{legacy['adversarial']} 对抗场景违反 single-flight/并发一致性不变量")
    print(f"- content-keyed flock + 锁内 cache recheck：{hard['unsafe_passes']}/{hard['adversarial']} 违反安全不变量；{hard['false_rejects']}/{hard['positive_controls']} 正向控制误拒绝")
    print(f"- 运行时：{enf['passed']}/{enf['total']} 场景符合预期")
    print(f"- HTTP 请求次数：{enf['actual_http_requests']}/{enf['expected_http_requests']}")
    print(f"- atomic commit 次数：{enf['actual_commits']}/{enf['expected_commits']}")
    print(f"- leader 硬退出：{enf['actual_crash_exit']}/{enf['expected_crash_exit']}；follower 等待/接管路径已命中")
    print(f"- 锁后复用已提交 cache：{enf['postlock_cache_reuses']} 次")
    print(f"\n结果目录：{OUT}")


if __name__=="__main__":main()
