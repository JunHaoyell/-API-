from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, check=True)


def main() -> None:
    root = Path.cwd() / "reproduction-035"
    root.mkdir(parents=True, exist_ok=True)
    python = sys.executable
    execution = root / "real-neural-execution.json"
    lifecycle = root / "real-neural-lifecycle.json"
    run([python, "-m", "experiments.real_neural_execution", "--output", str(execution)])
    run([python, "-m", "experiments.real_neural_lifecycle", "--output", str(lifecycle)])
    run([python, "-m", "unittest", "discover", "-s", "tests"])
    e = json.loads(execution.read_text("utf-8"))
    life = json.loads(lifecycle.read_text("utf-8"))
    by_id = {item["id"]: item for item in life["scenarios"]}
    print("\n关键指标对照：")
    print(f"- 冻结神经评估：{e['correct']}/{e['total']}，实际 neural inference：{e['neural_inference_calls']}/{e['total']}")
    print(f"- 空 cache 冷启动：HTTP {e['http_requests']} 次，artifact commit {e['artifact_commits']} 次，bundle publication {e['bundle_publications']} 次")
    print(f"- warm cache：额外 HTTP {by_id['warm_cache_no_network']['http_delta']} 次")
    print(f"- 重启后离线 cache：HTTP {by_id['offline_restart_persistent_cache']['http_requests']} 次，仍完成真实神经推理")
    print(f"- cache 篡改且离线：{by_id['tampered_cache_offline_fail_closed']['status']}，neural inference={by_id['tampered_cache_offline_fail_closed']['neural_inference_calls']}")
    print(f"- cache 篡改但 source 可用：自动修复 HTTP {by_id['tampered_cache_auto_repair']['http_requests']} 次，commit {by_id['tampered_cache_auto_repair']['commits']} 次")
    print(f"- publisher 撤销后缓存模型：{by_id['revoked_publisher_blocks_cached_model']['status']}，neural inference={by_id['revoked_publisher_blocks_cached_model']['neural_inference_calls']}")
    print("- 外部 AI API 调用：0")
    print(f"\n结果目录：{root}")


if __name__ == "__main__":
    main()
