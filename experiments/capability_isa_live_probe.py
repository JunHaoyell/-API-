from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

from playwright.sync_api import sync_playwright

from experiments.capability_isa_fixture import generic_program, lease_for
from experiments.native_platform_probe import find_prompt_api_chrome
from vdnc_vm.capability_isa import CapabilityISAVM, CapabilityISAError

ROOT = Path(__file__).resolve().parents[1]
BROWSER_ROOT = ROOT / "browser/experiment051"


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        pass


@contextlib.contextmanager
def _server():
    handler = lambda *a, **kw: _Quiet(*a, directory=str(BROWSER_ROOT), **kw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return int(s.getsockname()[1])


def _wait(port: int, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            last = e; time.sleep(.25)
    raise RuntimeError(f"CDP not ready: {last}")


class ChromeOpaqueLeaseExecutor:
    """Provider-specific executor hidden behind the generic CapabilityLeaseExecutor protocol."""
    def __init__(self, page):
        self.page = page
        self.calls = 0

    def invoke(self, lease, request: Mapping[str, Any]) -> Any:
        # The VM gives us an opaque lease and generic request. Provider identity is not
        # encoded in bytecode. This adapter owns the browser-specific call surface.
        del lease
        self.calls += 1
        return self.page.evaluate("async req => await window.exp051Invoke(req)", dict(request))


def run_live(*, allow_platform_download: bool, headless: bool, profile_dir: Path) -> dict:
    executable = find_prompt_api_chrome()
    if not executable:
        return {"passed": False, "observation_status": "probe_unavailable", "reason": "google_chrome_not_found"}
    profile_dir.mkdir(parents=True, exist_ok=True)
    port = _port()
    args = [executable, f"--remote-debugging-port={port}", f"--user-data-dir={profile_dir}", "--no-first-run", "--no-default-browser-check", "about:blank"]
    if headless:
        args.insert(-1, "--headless=new")
    stderr = tempfile.NamedTemporaryFile(prefix="vdnc051-chrome-", delete=False)
    stderr.close()
    err_path = Path(stderr.name)
    err_handle = err_path.open("w")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=err_handle)
    try:
        version = _wait(port)
        err_handle.close()
        with _server() as base, sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            context = browser.contexts[0]
            page = context.new_page()
            external: list[str] = []
            page.on("request", lambda req: external.append(req.url) if not req.url.startswith(base) else None)
            page.goto(base + "/index.html", wait_until="load", timeout=30_000)
            page.wait_for_function("window.__EXP051_DISCOVERY__ !== undefined", timeout=30_000)
            discovery = page.evaluate("window.__EXP051_DISCOVERY__")
            availability = discovery.get("availability", "unavailable")
            if availability in {"downloadable", "downloading"} and not allow_platform_download:
                return {
                    "passed": False,
                    "observation_status": "observed",
                    "availability": availability,
                    "reason": "platform_provisioning_pending_user_activation",
                    "browser_version": version.get("Browser"),
                }
            if availability == "unavailable":
                return {"passed": False, "observation_status": "observed", "availability": availability, "reason": discovery.get("error") or "unavailable"}

            page.click("#prepare")
            page.wait_for_function("window.__EXP051_PREPARE__ !== undefined", timeout=600_000)
            prepare = page.evaluate("window.__EXP051_PREPARE__")
            if not prepare.get("ok"):
                return {"passed": False, "observation_status": "observed", "availability": availability, "prepare": prepare, "reason": "prepare_failed"}

            lease = lease_for("live-opaque")
            program = generic_program()
            executor = ChromeOpaqueLeaseExecutor(page)
            # Critical empirical step: force the web page offline before bytecode reaches cap.invoke.
            context.set_offline(True)
            try:
                result = CapabilityISAVM(executor).run(program, {"textgen": lease})
            finally:
                context.set_offline(False)

            public_result = result.as_dict()
            provider_free = not ({"provider", "provider_id", "model", "backend", "api_surface", "adapter_id"} & set(public_result))
            page.close(); browser.close()
            return {
                "passed": bool(result.verified and result.output == {"value": 7} and provider_free and executor.calls == 1),
                "observation_status": "observed",
                "availability": prepare.get("availabilityAfterCreate") or availability,
                "browser_version": version.get("Browser"),
                "prepare": prepare,
                "offline_during_cap_invoke": True,
                "program_digest": program.digest,
                "public_execution_result": public_result,
                "public_result_provider_free": provider_free,
                "capability_invocations": executor.calls,
                "external_page_requests_seen": external,
                "external_page_request_count": len(external),
                "claim_boundary": "Browser context was offline during cap.invoke. This is strong page-path local-execution evidence, not packet capture of OS/browser service processes.",
            }
    except CapabilityISAError as e:
        return {"passed": False, "observation_status": "execution_failed", "reason": str(e)}
    except Exception as e:
        return {"passed": False, "observation_status": "probe_failed", "reason": str(e)}
    finally:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=8)
            except Exception: proc.kill()
        try: err_path.unlink(missing_ok=True)
        except Exception: pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--allow-platform-download", action="store_true")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()
    out = Path(args.output)
    report = {
        "experiment": 51,
        "kind": "live-capability-isa-execution",
        "host": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
        "result": run_live(
            allow_platform_download=args.allow_platform_download,
            headless=args.headless,
            profile_dir=out.parent / "chrome-native-profile",
        ),
    }
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"experiment": 51, **{k: report["result"].get(k) for k in ("passed", "observation_status", "availability", "reason", "program_digest", "offline_during_cap_invoke", "capability_invocations")}}, ensure_ascii=False))

if __name__ == "__main__":
    main()
