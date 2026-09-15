from __future__ import annotations

import argparse
import contextlib
import json
import platform
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from playwright.sync_api import sync_playwright

from experiments.native_platform_probe import find_prompt_api_chrome
from experiments.neural_execution_fixture import frozen_eval


ROOT = Path(__file__).resolve().parents[1]
BROWSER_ROOT = ROOT / "browser" / "experiment058"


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
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait(port: int, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as response:
                return json.loads(response.read().decode())
        except Exception as exc:
            last = exc
            time.sleep(0.25)
    raise RuntimeError(f"Chrome CDP not ready: {last}")


def run_live(
    *,
    allow_platform_download: bool = False,
    headless: bool = False,
    on_ready: Callable[[Any, dict, dict], dict] | None = None,
) -> dict:
    executable = find_prompt_api_chrome()
    if not executable:
        return {"passed": False, "status": "probe_unavailable", "reason": "google_chrome_not_found"}
    profile = Path.home() / ".vdnc-vm" / "chrome-language-model-profile"
    profile.mkdir(parents=True, exist_ok=True)
    port = _port()
    command = [
        executable, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check", "about:blank",
    ]
    if headless:
        command.insert(-1, "--headless=new")
    stderr = tempfile.NamedTemporaryFile(prefix="vdnc058-chrome-", delete=False)
    stderr.close()
    stderr_path = Path(stderr.name)
    stderr_handle = stderr_path.open("w")
    proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=stderr_handle)
    try:
        version = _wait(port)
        stderr_handle.close()
        with _server() as base, sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            context = browser.contexts[0]
            page = context.new_page()
            external: list[str] = []
            page.on("request", lambda req: external.append(req.url) if not req.url.startswith(base) else None)
            page.goto(base + "/index.html", wait_until="load", timeout=30_000)
            page.wait_for_function("window.__EXP058_DISCOVERY__ !== undefined", timeout=30_000)
            discovery = page.evaluate("window.__EXP058_DISCOVERY__")
            availability = discovery.get("availability", "unavailable")
            if availability in {"downloadable", "downloading"} and not allow_platform_download:
                return {"passed": False, "status": "provisioning_pending", "availability": availability}
            if availability == "unavailable":
                return {"passed": False, "status": "unavailable", "discovery": discovery}
            page.click("#prepare")
            page.wait_for_function("window.__EXP058_PREPARE__ !== undefined", timeout=600_000)
            prepare = page.evaluate("window.__EXP058_PREPARE__")
            if not prepare.get("ok"):
                return {"passed": False, "status": "prepare_failed", "prepare": prepare}

            context.set_offline(True)
            try:
                readiness = page.evaluate("async () => await window.exp058Readiness()")
                rows = []
                integration = None
                if readiness["passed"]:
                    if on_ready is not None:
                        integration = on_ready(page, prepare, readiness)
                        rows = list(integration.get("native_eval_rows", []))
                    else:
                        for text, expected in frozen_eval():
                            try:
                                label = page.evaluate("async text => await window.exp058Classify(text)", text)
                                rows.append({"text": text, "expected": expected, "label": label, "passed": label == expected})
                            except Exception as exc:
                                rows.append({"text": text, "expected": expected, "passed": False, "error": str(exc)})
            finally:
                context.set_offline(False)
            diagnostics = page.evaluate("window.exp058Diagnostics()")
            page.close(); browser.close()
            return {
                "passed": bool(readiness["passed"] and len(rows) == 8 and all(row["passed"] for row in rows) and not external),
                "status": "observed",
                "browser_version": version.get("Browser"),
                "availability": prepare.get("availabilityAfterCreate") or availability,
                "readiness": readiness,
                "eval_total": len(rows),
                "eval_passed": sum(row["passed"] for row in rows),
                "eval_rows": rows,
                "offline_during_challenge_and_eval": True,
                "external_page_requests": external,
                "external_page_request_count": len(external),
                "diagnostics": diagnostics,
                "integration": integration,
                "external_ai_api_calls": 0,
            }
    except Exception as exc:
        return {"passed": False, "status": "probe_failed", "reason": str(exc)}
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()
        try:
            stderr_handle.close()
            stderr_path.unlink(missing_ok=True)
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--allow-platform-download", action="store_true")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    result = run_live(
        allow_platform_download=args.allow_platform_download,
        headless=args.headless,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "experiment": 58,
        "host": {"system": platform.system(), "machine": platform.machine()},
        "result": result,
    }, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: result.get(key) for key in (
        "passed", "status", "availability", "eval_total", "eval_passed", "reason"
    )}, ensure_ascii=False))


if __name__ == "__main__":
    main()
