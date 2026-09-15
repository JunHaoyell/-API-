from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from experiments.bundled_runtime_probe import (
    INSTALLED_PYTHON_PREFIX, interpreter_dependencies, run_embedded_runtime,
    signature_valid,
)
from experiments.native_app_probe import run_probe as run_native_app_probe

ROOT = Path(__file__).resolve().parents[1]
SOURCE_APP = ROOT / "dist" / "VDNC Preview.app"
DMG = ROOT / "dist" / "VDNC-Preview-0.2.dmg"


def sanitized_environment(home: Path, temporary: Path) -> dict[str, str]:
    return {
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "PATH": "/usr/bin:/bin",
        "LANG": "en_US.UTF-8",
    }


def architectures(binary: Path) -> tuple[str, ...]:
    output = subprocess.run(
        ["lipo", "-archs", str(binary)], capture_output=True, text=True, check=True
    ).stdout
    return tuple(output.split())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_probe() -> dict:
    dmg_verification = subprocess.run(
        ["hdiutil", "verify", str(DMG)], capture_output=True, text=True
    )
    with tempfile.TemporaryDirectory(prefix="vdnc-exp065-") as temporary_name:
        temporary = Path(temporary_name)
        mount = temporary / "mounted"
        mount.mkdir()
        attached = False
        try:
            subprocess.run([
                "hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint",
                str(mount), str(DMG),
            ], capture_output=True, text=True, check=True)
            attached = True
            mounted_app = mount / "VDNC Preview.app"
            applications_link = mount / "Applications"
            mounted_layout_valid = mounted_app.is_dir() and applications_link.is_symlink()
            install_root = temporary / "Relocated 安装 Path"
            installed_app = install_root / "VDNC Preview.app"
            shutil.copytree(mounted_app, installed_app, symlinks=True)
        finally:
            if attached:
                subprocess.run(
                    ["hdiutil", "detach", str(mount)],
                    capture_output=True, text=True, check=True,
                )

        home = temporary / "clean-home"
        temp_runtime = temporary / "clean-tmp"
        home.mkdir()
        temp_runtime.mkdir()
        clean_env = sanitized_environment(home, temp_runtime)
        native = run_native_app_probe(
            installed_app,
            base_environment=clean_env,
            working_directory=temporary,
        )
        arm, arm_images = run_embedded_runtime(
            installed_app, architecture="arm64", base_environment=clean_env
        )
        x86, x86_images = run_embedded_runtime(
            installed_app, architecture="x86_64", base_environment=clean_env
        )
        app_binary = installed_app / "Contents" / "MacOS" / "VDNCPreview"
        python_binary = installed_app / "Contents" / "MacOS" / "python3"
        app_arches = architectures(app_binary)
        python_arches = architectures(python_binary)
        info = plistlib.loads((installed_app / "Contents" / "Info.plist").read_bytes())
        dependencies = interpreter_dependencies(installed_app)
        installed_prefix = str(installed_app.resolve())
        arm_paths = list(arm["module_paths"].values())
        x86_paths = list(x86["module_paths"].values())
        all_images = arm_images + x86_images
        original_root = str(ROOT.resolve())
        checks = {
            "dmg_checksum_valid": dmg_verification.returncode == 0,
            "dmg_contains_app_and_applications_link": mounted_layout_valid,
            "relocated_copy_outlives_unmount": installed_app.is_dir() and not mounted_app.exists(),
            "app_shell_is_universal2": set(app_arches) == {"arm64", "x86_64"},
            "embedded_python_is_universal2": set(python_arches) == {"arm64", "x86_64"},
            "relocated_signature_valid": signature_valid(installed_app),
            "sanitized_environment_native_app_passed": native["passed"],
            "arm64_verified_neural_execution": arm["machine"] == "arm64" and arm["verified"] and arm["output"] == "negative",
            "x86_64_verified_neural_execution": x86["machine"] == "x86_64" and x86["verified"] and x86["output"] == "negative",
            "both_architectures_use_relocated_modules": all(
                path.startswith(installed_prefix) for path in arm_paths + x86_paths
            ),
            "installed_python_framework_not_loaded": not any(
                INSTALLED_PYTHON_PREFIX in path for path in all_images
            ),
            "original_project_path_not_used": original_root not in json.dumps({
                "arm": arm, "x86": x86, "images": all_images,
            }),
            "interpreter_dependency_remains_relocatable": (
                "@executable_path/../Frameworks/libpython3.14.dylib" in dependencies
                and INSTALLED_PYTHON_PREFIX not in dependencies
            ),
            "bundle_version_is_065": info.get("CFBundleVersion") == "65",
            "external_ai_api_calls_zero": native["checks"]["external_ai_api_calls_zero"],
        }
        return {
            "passed": all(checks.values()),
            "checks": checks,
            "passed_checks": sum(checks.values()),
            "total_checks": len(checks),
            "dmg": {
                "path": str(DMG),
                "bytes": DMG.stat().st_size,
                "sha256": sha256_file(DMG),
            },
            "installed_path": str(installed_app),
            "architectures": {"app": app_arches, "python": python_arches},
            "arm64": arm,
            "x86_64": x86,
            "dynamic_images": {
                "arm64": len(arm_images),
                "x86_64": len(x86_images),
                "installed_python_framework": [],
            },
            "native_app": native,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = run_probe()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"experiment": 65, "result": result}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "experiment": 65,
        "passed": result["passed"],
        "checks": f"{result['passed_checks']}/{result['total_checks']}",
    }, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
