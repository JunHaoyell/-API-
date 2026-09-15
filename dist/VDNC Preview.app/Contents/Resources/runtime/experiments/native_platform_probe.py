from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil


ROOT = Path(__file__).resolve().parents[1]
BROWSER_ROOT = ROOT / "browser/experiment049"
APPLE_PROBE = ROOT / "native/experiment050/apple_foundation_baseline_probe.swift"
APPLE_STRUCTURED_PROBE = ROOT / "native/experiment050/apple_foundation_structured_probe.swift"




def find_prompt_api_chrome() -> str | None:
    """Return a Google Chrome executable, not an arbitrary Chromium-family browser.

    Experiment 050 treats Chrome Prompt API as a specific platform capability.
    Edge/Chromium absence must not be misreported as Chrome capability evidence.
    """
    override = os.environ.get("EXP050_CHROME") or os.environ.get("EXP048_BROWSER")
    candidates: list[str] = []
    if override:
        candidates.append(override)
    system = platform.system().lower()
    if system == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Google Chrome Dev.app/Contents/MacOS/Google Chrome Dev",
            "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
        ])
    elif system == "windows":
        local = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("PROGRAMFILES", "")
        pfx86 = os.environ.get("PROGRAMFILES(X86)", "")
        candidates.extend([
            str(Path(local) / "Google/Chrome/Application/chrome.exe"),
            str(Path(pf) / "Google/Chrome/Application/chrome.exe"),
            str(Path(pfx86) / "Google/Chrome/Application/chrome.exe"),
        ])
    else:
        for name in ("google-chrome", "google-chrome-stable", "google-chrome-beta", "google-chrome-unstable"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for item in candidates:
        if item and Path(item).is_file():
            return item
    return None


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        pass


@contextlib.contextmanager
def browser_server():
    handler = lambda *a, **kw: _QuietHandler(*a, directory=str(BROWSER_ROOT), **kw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_cdp(port: int, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:  # pragma: no cover - host timing dependent
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError(f"Chrome DevTools endpoint did not become ready: {last_error}")


def _deep_text(page, url: str, limit: int = 20000) -> dict:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=20_000)
        page.wait_for_timeout(800)
        text = page.evaluate(
            """() => {
              const out = [];
              const walk = (node) => {
                if (!node) return;
                if (node.nodeType === Node.TEXT_NODE) {
                  const t = (node.textContent || '').trim();
                  if (t) out.push(t);
                  return;
                }
                if (node.shadowRoot) walk(node.shadowRoot);
                for (const child of (node.childNodes || [])) walk(child);
              };
              walk(document.documentElement);
              return out.join('\\n');
            }"""
        )
        return {"ok": True, "url": url, "title": page.title(), "text": str(text)[:limit]}
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)}


def _browser_host_resources(profile_dir: Path) -> dict:
    disk = shutil.disk_usage(profile_dir)
    mem = psutil.virtual_memory()
    return {
        "cpu_logical": os.cpu_count(),
        "memory_total_bytes": int(mem.total),
        "memory_total_gib": round(mem.total / (1024 ** 3), 2),
        "profile_volume_free_bytes": int(disk.free),
        "profile_volume_free_gib": round(disk.free / (1024 ** 3), 2),
        "machine": platform.machine(),
        "system": platform.system(),
        "release": platform.release(),
    }


def probe_browser(*, allow_platform_download: bool, headless: bool, profile_dir: str | Path | None = None) -> dict:
    """Probe Chrome using a native browser process and CDP.

    Important methodological constraint: do NOT use playwright.chromium.launch().
    Playwright's normal Chromium launch defaults disable component updates/background
    networking and can suppress the very platform-managed provisioning path under test.
    """
    from playwright.sync_api import sync_playwright

    executable = find_prompt_api_chrome()
    if not executable:
        return {
            "available": False,
            "observation_status": "probe_unavailable",
            "reason": "google_chrome_not_found",
            "launch_mode": "native-cdp",
            "playwright_default_launch_args_used": False,
        }

    profile = Path(profile_dir) if profile_dir else (ROOT / "reproduction-050" / "chrome-native-profile")
    profile.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    args = [
        executable,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "about:blank",
    ]
    if headless:
        args.insert(-1, "--headless=new")

    external_requests: list[str] = []
    proc = None
    chrome_stderr = ""
    try:
        stderr_file = tempfile.NamedTemporaryFile(prefix="vdnc-chrome-", suffix=".stderr", delete=False)
        stderr_path = Path(stderr_file.name)
        stderr_file.close()
        stderr_handle = stderr_path.open("w", encoding="utf-8")
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=stderr_handle, text=True)
        version_info = _wait_cdp(port)
        stderr_handle.close()

        with browser_server() as base_url, sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.new_page()
            page.on("request", lambda req: external_requests.append(req.url) if not req.url.startswith(base_url) else None)
            page.goto(base_url + "/index.html", wait_until="load", timeout=30_000)
            page.wait_for_function("window.__EXP049_DISCOVERY__ !== undefined", timeout=30_000)
            discovery = page.evaluate("window.__EXP049_DISCOVERY__")
            environment = page.evaluate(
                """() => ({
                  isSecureContext,
                  userAgent: navigator.userAgent,
                  language: navigator.language,
                  hardwareConcurrency: navigator.hardwareConcurrency,
                  deviceMemory: navigator.deviceMemory ?? null,
                  languageModelPresent: typeof globalThis.LanguageModel !== 'undefined',
                  webNNPresent: !!(navigator.ml && typeof navigator.ml.createContext === 'function')
                })"""
            )
            language = discovery.get("chromeLanguageModel", {})
            availability = language.get("availability", "unavailable")
            prepare = None
            challenge = None
            offline_challenge = False

            should_prepare = availability == "available" or (allow_platform_download and availability in {"downloadable", "downloading"})
            if should_prepare:
                # A real click supplies the user activation Chrome requires for browser-managed provisioning.
                page.click("#prepare")
                page.wait_for_function("window.__EXP049_PREPARE__ !== undefined", timeout=600_000)
                prepare = page.evaluate("window.__EXP049_PREPARE__")
                if prepare and prepare.get("ok"):
                    context.set_offline(True)
                    page.click("#challenge")
                    page.wait_for_function("window.__EXP049_CHALLENGE__ !== undefined", timeout=120_000)
                    challenge = page.evaluate("window.__EXP049_CHALLENGE__")
                    offline_challenge = bool(challenge and challenge.get("ok"))
                    context.set_offline(False)

            diag_page = context.new_page()
            chrome_version_page = _deep_text(diag_page, "chrome://version")
            on_device = _deep_text(diag_page, "chrome://on-device-internals")
            components = _deep_text(diag_page, "chrome://components")
            diag_page.close()
            page.close()
            # Disconnecting Playwright does not need to be evidence of browser shutdown;
            # the process is explicitly terminated below.
            browser.close()

        try:
            chrome_stderr = stderr_path.read_text("utf-8", errors="replace")[-12000:]
        except Exception:
            chrome_stderr = ""
        try:
            stderr_path.unlink(missing_ok=True)
        except Exception:
            pass

    except Exception as exc:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        return {
            "available": False,
            "observation_status": "probe_failed",
            "reason": "browser_probe_failed",
            "error": str(exc),
            "browser_executable": executable,
            "profile_dir": str(profile),
            "launch_mode": "native-cdp",
            "playwright_default_launch_args_used": False,
            "launch_args": args[1:],
            "host_resources": _browser_host_resources(profile),
            "chrome_stderr": chrome_stderr,
        }
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()

    return {
        "available": True,
        "observation_status": "observed",
        "browser_executable": executable,
        "browser_version": version_info.get("Browser"),
        "protocol_version": version_info.get("Protocol-Version"),
        "profile_dir": str(profile),
        "launch_mode": "native-cdp",
        "playwright_default_launch_args_used": False,
        "launch_args": args[1:],
        "host_resources": _browser_host_resources(profile),
        "page_environment": environment,
        "discovery": discovery,
        "prepare": prepare,
        "challenge": challenge,
        "offline_challenge_passed": offline_challenge,
        "external_page_requests": external_requests,
        "external_page_request_count": len(external_requests),
        "allow_platform_download": allow_platform_download,
        "headless": headless,
        "chrome_version_page": chrome_version_page,
        "on_device_internals": on_device,
        "components_page": components,
        "chrome_stderr": chrome_stderr,
        "claim_boundary": (
            "Chrome was launched natively with a dedicated persistent profile and then attached over CDP, "
            "so Playwright's component-update/background-networking disabling launch defaults were not used. "
            "Offline browser-context challenge is page-path runtime evidence, not packet capture of browser/OS services."
        ),
    }


def _run_text(cmd: list[str], timeout: int = 20) -> dict:
    try:
        c = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)
        return {"returncode": c.returncode, "stdout": c.stdout[-12000:], "stderr": c.stderr[-12000:]}
    except Exception as exc:
        return {"returncode": None, "error": str(exc)}


def _compile_swift_probe(xcrun: str, source: Path, binary: Path) -> dict:
    completed = subprocess.run(
        [xcrun, "swiftc", "-parse-as-library", str(source), "-o", str(binary)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    return {
        "returncode": completed.returncode,
        "stdout": completed.stdout[-12000:],
        "stderr": completed.stderr[-12000:],
        "source": str(source),
        "binary": str(binary),
    }


def _run_json_probe(binary: Path, timeout: int = 180) -> dict:
    run = subprocess.run([str(binary)], capture_output=True, text=True, check=False, timeout=timeout)
    try:
        payload = json.loads(run.stdout.strip().splitlines()[-1]) if run.stdout.strip() else {}
    except Exception:
        payload = {"raw_stdout": run.stdout[-12000:]}
    return {
        "returncode": run.returncode,
        "payload": payload,
        "stdout": run.stdout[-12000:],
        "stderr": run.stderr[-12000:],
    }


def probe_apple() -> dict:
    """Two-stage Apple probe.

    Stage 1 deliberately references only the baseline FoundationModels availability
    surface. Stage 2 separately compiles/runs a @Generable structured-output
    challenge. Newer SDK-only inspection APIs must never make the baseline capability
    disappear.
    """
    if sys.platform != "darwin":
        return {"available": False, "observation_status": "not_applicable", "reason": "not_macos"}

    diagnostics = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "mac_ver": platform.mac_ver()[0],
        "sw_vers": _run_text(["/usr/bin/sw_vers"]) if Path("/usr/bin/sw_vers").exists() else None,
        "xcode_select": _run_text(["/usr/bin/xcode-select", "-p"]) if Path("/usr/bin/xcode-select").exists() else None,
    }
    xcrun = shutil.which("xcrun")
    if not xcrun:
        return {
            "available": False,
            "observation_status": "probe_unavailable",
            "reason": "xcrun_missing",
            "diagnostics": diagnostics,
        }
    diagnostics["swiftc_version"] = _run_text([xcrun, "swiftc", "--version"])
    diagnostics["macos_sdk_path"] = _run_text([xcrun, "--sdk", "macosx", "--show-sdk-path"])
    diagnostics["macos_sdk_version"] = _run_text([xcrun, "--sdk", "macosx", "--show-sdk-version"])

    base_binary = Path(tempfile.gettempdir()) / "vdnc-exp050-apple-availability"
    structured_binary = Path(tempfile.gettempdir()) / "vdnc-exp050-apple-structured"
    base_compile = _compile_swift_probe(xcrun, APPLE_PROBE, base_binary)
    if base_compile["returncode"] != 0:
        return {
            "available": False,
            "observation_status": "probe_failed",
            "reason": "swift_baseline_probe_compile_failed",
            "probe_stage": "baseline_availability",
            "compile": {"baseline": base_compile},
            "diagnostics": diagnostics,
            "claim_boundary": (
                "Baseline FoundationModels availability probe failed to compile. This is evidence about the SDK/toolchain path, "
                "not proof that the physical device lacks Apple Intelligence."
            ),
        }

    try:
        base_run = _run_json_probe(base_binary, timeout=60)
    finally:
        base_binary.unlink(missing_ok=True)
    base_payload = base_run["payload"]
    if base_run["returncode"] != 0:
        return {
            "available": False,
            "observation_status": "probe_failed",
            "reason": "swift_baseline_probe_execution_failed",
            "probe_stage": "baseline_availability",
            "probe": base_payload,
            "compile": {"baseline": base_compile},
            "runs": {"baseline": base_run},
            "diagnostics": diagnostics,
        }

    # Baseline observation succeeded even when the model is unavailable. Keep that
    # distinct from semantic contract conformance.
    report = {
        "available": True,
        "observation_status": "observed",
        "reason": None,
        "probe_stage": "baseline_observed",
        "probe": dict(base_payload),
        "compile": {"baseline": base_compile},
        "runs": {"baseline": base_run},
        "diagnostics": diagnostics,
        "claim_boundary": (
            "SystemLanguageModel is a platform-defined on-device API. Baseline availability and structured semantic conformance "
            "are measured in separate compile/run stages so newer SDK-only symbols cannot erase older valid evidence. "
            "This is host-local runtime evidence, not hardware/remote attestation."
        ),
    }

    if base_payload.get("availability") != "available":
        report["probe"]["structured_probe_status"] = "not_run_model_unavailable"
        return report

    structured_compile = _compile_swift_probe(xcrun, APPLE_STRUCTURED_PROBE, structured_binary)
    report["compile"]["structured"] = structured_compile
    if structured_compile["returncode"] != 0:
        report["probe"]["structured_probe_status"] = "compile_failed"
        report["probe"]["structured_probe_compile_error"] = structured_compile.get("stderr")
        report["reason"] = "swift_structured_probe_compile_failed"
        return report

    try:
        structured_run = _run_json_probe(structured_binary, timeout=180)
    finally:
        structured_binary.unlink(missing_ok=True)
    report["runs"]["structured"] = structured_run
    structured_payload = structured_run["payload"]
    report["probe"]["structured_probe_status"] = "observed" if structured_run["returncode"] == 0 else "execution_failed"
    report["probe"]["structured_api_present"] = structured_payload.get("structured_api_present")
    report["probe"]["challenge_executed"] = bool(structured_payload.get("challenge_executed"))
    report["probe"]["challenge_passed"] = bool(structured_payload.get("challenge_passed"))
    report["probe"]["challenge_value"] = structured_payload.get("challenge_value")
    report["probe"]["challenge_error"] = structured_payload.get("challenge_error")
    report["probe"]["semantic_profile_id"] = structured_payload.get("semantic_profile_id")
    if structured_run["returncode"] != 0:
        report["reason"] = "swift_structured_probe_execution_failed"
    elif not report["probe"]["challenge_passed"]:
        report["reason"] = "structured_semantic_challenge_failed"
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--allow-platform-download", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--browser-profile")
    args = ap.parse_args()
    report = {
        "experiment": 49,
        "revision": "050-r1-instrumentation",
        "kind": "target-native-platform-probe",
        "browser": probe_browser(
            allow_platform_download=args.allow_platform_download,
            headless=args.headless,
            profile_dir=args.browser_profile,
        ),
        "apple": probe_apple(),
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "experiment": 49,
        "browser_available": report["browser"].get("available"),
        "browser_probe_status": report["browser"].get("observation_status"),
        "chrome_language_availability": report["browser"].get("discovery", {}).get("chromeLanguageModel", {}).get("availability"),
        "chrome_language_api_present": report["browser"].get("discovery", {}).get("chromeLanguageModel", {}).get("apiPresent"),
        "chrome_offline_challenge": report["browser"].get("offline_challenge_passed", False),
        "webnn_present": report["browser"].get("discovery", {}).get("webnn", {}).get("apiPresent", False),
        "apple_probe_available": report["apple"].get("available"),
        "apple_probe_status": report["apple"].get("observation_status"),
        "apple_probe_reason": report["apple"].get("reason"),
        "apple_model_availability": report["apple"].get("probe", {}).get("availability"),
        "apple_unavailable_reason": report["apple"].get("probe", {}).get("unavailable_reason"),
        "apple_challenge": report["apple"].get("probe", {}).get("challenge_passed", False),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
