from __future__ import annotations

import importlib.util
import ssl
import subprocess
import sys
from pathlib import Path


def run(command: list[str]) -> None:
    print("运行：" + " ".join(command), flush=True)
    subprocess.run(command, check=True)


def preflight() -> None:
    required = ("cryptography", "torch", "safetensors", "certifi")
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    if missing:
        raise SystemExit(
            "Experiment 037 missing dependencies: "
            + ", ".join(missing)
            + "\nInstall with the same interpreter: "
            + sys.executable
            + " -m pip install -U cryptography torch safetensors certifi"
        )
    import certifi

    print("环境预检：")
    print(f"- Python: {sys.version.split()[0]}")
    print(f"- OpenSSL: {ssl.OPENSSL_VERSION}")
    print(f"- CA bundle: {certifi.where()}")
    print("- TLS verification: enabled (never bypassed)")


def main() -> None:
    preflight()
    root = Path(__file__).resolve().parents[1]
    out = root / "reproduction-037"
    out.mkdir(exist_ok=True)
    python = sys.executable
    execution = out / "public-text-transformer-execution.json"
    run(
        [
            python,
            "-m",
            "experiments.public_text_transformer_execution",
            "--output",
            str(execution),
        ]
    )
    run([python, "-m", "unittest", "discover", "-s", "tests"])
    print("\n关键指标对照：")
    print("- 应用只提交 natural-language text，不提交 token_ids")
    print("- cold cache 自动获取 public model + verified WordPiece vocab；外部 AI API=0")
    print("- tokenizer 与实际两层 Transformer forward 均 > 0")
    print("- known probe 应映射到标准 BERT uncased token IDs")
    print("- warm cache 额外 HTTP=0")
    print("- 重建 registry 且不配置 source 后仍可离线 tokenize + Transformer inference")
    print(f"\n结果目录：{out}")


if __name__ == "__main__":
    main()
