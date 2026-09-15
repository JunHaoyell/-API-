from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from experiments.native_app_probe import run_probe as run_native_app_probe

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "dist" / "VDNC Preview.app"
CONTENTS = APP / "Contents"
PYTHON = CONTENTS / "MacOS" / "python3"
PYTHON_HOME = CONTENTS / "Resources" / "python"
RUNTIME = CONTENTS / "Resources" / "runtime"
FRAMEWORKS = CONTENTS / "Frameworks"
INSTALLED_PYTHON_PREFIX = "/Library/Frameworks/Python.framework"


def bundle_paths(app: Path = APP) -> tuple[Path, Path, Path, Path]:
    contents = app / "Contents"
    return (
        contents / "MacOS" / "python3",
        contents / "Resources" / "python",
        contents / "Resources" / "runtime",
        contents / "Frameworks",
    )


def embedded_environment(
    app: Path = APP,
    *,
    base_environment: dict[str, str] | None = None,
    trace_libraries: bool = False,
) -> dict[str, str]:
    python, python_home, runtime, _frameworks = bundle_paths(app)
    del python
    env = dict(os.environ if base_environment is None else base_environment)
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE"):
        env.pop(name, None)
    env.update({
        "PYTHONHOME": str(python_home),
        "PYTHONPATH": str(runtime),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
    })
    if trace_libraries:
        env["DYLD_PRINT_LIBRARIES"] = "1"
    return env


def interpreter_dependencies(app: Path = APP) -> str:
    python, _python_home, _runtime, _frameworks = bundle_paths(app)
    return subprocess.run(
        ["otool", "-L", str(python)], capture_output=True, text=True, check=True
    ).stdout


def run_embedded_runtime(
    app: Path = APP,
    *,
    architecture: str | None = None,
    base_environment: dict[str, str] | None = None,
) -> tuple[dict, list[str]]:
    python, _python_home, _runtime, _frameworks = bundle_paths(app)
    script = r'''
import ctypes, json, platform, site, sys, tempfile
import cffi, cryptography, psutil, vdnc_vm
from vdnc_vm.preview_runtime import SentimentPreviewRuntime, compile_preview_intent
runtime = SentimentPreviewRuntime(tempfile.mkdtemp(prefix="vdnc-embedded-"))
result = runtime.run(
    compile_preview_intent({"type": "sentiment", "text": "awful useless practice"}),
    lambda _phase: None,
)
dyld = ctypes.CDLL(None)
dyld._dyld_image_count.restype = ctypes.c_uint32
dyld._dyld_get_image_name.argtypes = [ctypes.c_uint32]
dyld._dyld_get_image_name.restype = ctypes.c_char_p
images = sorted({
    dyld._dyld_get_image_name(index).decode("utf-8")
    for index in range(dyld._dyld_image_count())
    if dyld._dyld_get_image_name(index)
})
print("VDNC_EMBEDDED_RESULT=" + json.dumps({
    "executable": sys.executable,
    "machine": platform.machine(),
    "prefix": sys.prefix,
    "base_prefix": sys.base_prefix,
    "user_site_enabled": site.ENABLE_USER_SITE,
    "module_paths": {
        "cryptography": cryptography.__file__,
        "cffi": cffi.__file__,
        "psutil": psutil.__file__,
        "vdnc_vm": vdnc_vm.__file__,
    },
    "output": result.output,
    "verified": result.verified,
    "memory_maps": images,
}, sort_keys=True))
'''
    with tempfile.TemporaryDirectory(prefix="vdnc-exp064-cwd-") as cwd:
        command = [str(python), "-c", script]
        if architecture is not None:
            command = ["arch", f"-{architecture}", *command]
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=embedded_environment(app, base_environment=base_environment),
            capture_output=True,
            text=True,
            check=True,
        )
    marker = next(
        line.removeprefix("VDNC_EMBEDDED_RESULT=")
        for line in completed.stdout.splitlines()
        if line.startswith("VDNC_EMBEDDED_RESULT=")
    )
    runtime = json.loads(marker)
    return runtime, runtime.pop("memory_maps")


def signature_valid(app: Path = APP) -> bool:
    return subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", str(app)],
        capture_output=True,
    ).returncode == 0


def run_probe() -> dict:
    required = [
        PYTHON,
        FRAMEWORKS / "libpython3.14.dylib",
        FRAMEWORKS / "libcrypto.3.dylib",
        FRAMEWORKS / "libssl.3.dylib",
        FRAMEWORKS / "libzstd.1.5.7.dylib",
        PYTHON_HOME / "lib" / "python3.14" / "LICENSE.txt",
    ]
    dependencies = interpreter_dependencies()
    runtime, loads = run_embedded_runtime()
    native = run_native_app_probe()
    module_paths = list(runtime["module_paths"].values())
    app_prefix = str(APP.resolve())
    installed_loads = [path for path in loads if INSTALLED_PYTHON_PREFIX in path]
    embedded_loads = [path for path in loads if path.startswith(app_prefix)]
    checks = {
        "required_runtime_files_bundled": all(path.is_file() for path in required),
        "interpreter_rebound_to_bundle": (
            "@executable_path/../Frameworks/libpython3.14.dylib" in dependencies
            and INSTALLED_PYTHON_PREFIX not in dependencies
        ),
        "dynamic_python_framework_loads_are_embedded": (
            not installed_loads
            and any("Contents/Frameworks/libpython3.14.dylib" in path for path in embedded_loads)
        ),
        "python_prefix_is_embedded": (
            runtime["prefix"].startswith(app_prefix)
            and runtime["base_prefix"].startswith(app_prefix)
            and runtime["executable"] == str(PYTHON)
        ),
        "all_required_modules_are_embedded": all(path.startswith(app_prefix) for path in module_paths),
        "external_user_site_disabled": runtime["user_site_enabled"] is False,
        "embedded_neural_output_verified": runtime["output"] == "negative" and runtime["verified"] is True,
        "deep_code_signature_valid": signature_valid(),
        "native_app_end_to_end_passed": native["passed"],
        "external_ai_api_calls_zero": native["checks"]["external_ai_api_calls_zero"],
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "passed_checks": sum(checks.values()),
        "total_checks": len(checks),
        "runtime": runtime,
        "dynamic_loads": {
            "embedded_count": len(embedded_loads),
            "installed_python_framework": installed_loads,
        },
        "interpreter_dependencies": dependencies.splitlines(),
        "native_app": native,
        "app_bytes": sum(path.stat().st_size for path in APP.rglob("*") if path.is_file()),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = run_probe()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"experiment": 64, "result": result}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "experiment": 64,
        "passed": result["passed"],
        "checks": f"{result['passed_checks']}/{result['total_checks']}",
    }, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
