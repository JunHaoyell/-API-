from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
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

from experiments.branch_dataflow_fixture import lease_for
from experiments.deadline_dataflow_fixture import deadline_program
from experiments.native_platform_probe import find_prompt_api_chrome
from vdnc_vm.capability_dataflow import CapabilityDataflowError, CapabilityDataflowVM

ROOT = Path(__file__).resolve().parents[1]
BROWSER_ROOT = ROOT / "browser/experiment055"


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None: pass


@contextlib.contextmanager
def _server():
    handler = lambda *a, **kw: _Quiet(*a, directory=str(BROWSER_ROOT), **kw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try: yield f"http://127.0.0.1:{server.server_port}"
    finally: server.shutdown(); server.server_close(); thread.join(timeout=5)


def _port() -> int:
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return int(s.getsockname()[1])


def _wait(port: int, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout; last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as r: return json.loads(r.read().decode())
        except Exception as e: last = e; time.sleep(.25)
    raise RuntimeError(f"CDP not ready: {last}")


class ChromeDataflowExecutor:
    """Privileged adapter that keeps capability-session binding outside bytecode.

    Experiment 055 maps two producer branches and one consumer lease to independent
    browser sessions. Provider identity remains hidden, while capability identity
    determines which isolated session is used.
    """
    def __init__(self, page, leases):
        self.page = page
        self._stage_by_handle = {lease.opaque_handle: stage for stage, lease in leases.items()}
        self.calls = 0
        self.call_stages: list[str] = []
        self.deadline_adapter_calls = 0

    def invoke(self, lease, request: Mapping[str, Any]) -> Any:
        stage = self._stage_by_handle.get(lease.opaque_handle)
        if stage is None:
            raise CapabilityDataflowError("unrecognized_live_capability_lease")
        self.calls += 1
        self.call_stages.append(stage)
        try:
            return self.page.evaluate(
                "async ({stage, req}) => await window.exp055Invoke(stage, req)",
                {"stage": stage, "req": dict(request)},
            )
        except Exception as exc:
            try:
                diag = self.page.evaluate("window.exp055Diagnostics ? window.exp055Diagnostics() : null")
            except Exception:
                diag = None
            raise CapabilityDataflowError(
                f"live_capability_invoke_failed:{stage}:{exc}; diagnostics={json.dumps(diag, ensure_ascii=False, sort_keys=True)}"
            ) from exc

    def invoke_many(self, entries) -> Mapping[str, Any]:
        batch = []
        for entry in entries:
            stage = self._stage_by_handle.get(entry["lease"].opaque_handle)
            if stage is None:
                raise CapabilityDataflowError("unrecognized_live_capability_lease")
            batch.append({"name": entry["name"], "stage": stage, "request": dict(entry["request"])})
        self.calls += len(batch)
        self.call_stages.extend(item["stage"] for item in batch)
        try:
            return self.page.evaluate("async entries => await window.exp055InvokeMany(entries)", batch)
        except Exception as exc:
            try:
                diag = self.page.evaluate("window.exp055Diagnostics ? window.exp055Diagnostics() : null")
            except Exception:
                diag = None
            raise CapabilityDataflowError(
                f"live_parallel_invoke_failed:{exc}; diagnostics={json.dumps(diag, ensure_ascii=False, sort_keys=True)}"
            ) from exc

    def invoke_many_deadline(self, entries, deadline_ms: int, fence_token: str) -> Mapping[str, Any]:
        batch = []
        for entry in entries:
            stage = self._stage_by_handle.get(entry["lease"].opaque_handle)
            if stage is None:
                raise CapabilityDataflowError("unrecognized_live_capability_lease")
            batch.append({"name": entry["name"], "stage": stage, "request": dict(entry["request"])})
        self.calls += len(batch)
        self.call_stages.extend(item["stage"] for item in batch)
        self.deadline_adapter_calls += 1
        try:
            return self.page.evaluate(
                "async ({entries, deadlineMs, fenceToken}) => await window.exp055InvokeManyDeadline(entries, deadlineMs, fenceToken)",
                {"entries": batch, "deadlineMs": deadline_ms, "fenceToken": fence_token},
            )
        except Exception as exc:
            try:
                diag = self.page.evaluate("window.exp055Diagnostics ? window.exp055Diagnostics() : null")
            except Exception:
                diag = None
            raise CapabilityDataflowError(
                f"live_deadline_invoke_failed:{exc}; diagnostics={json.dumps(diag, ensure_ascii=False, sort_keys=True)}"
            ) from exc


def _select_profile(output_parent: Path) -> tuple[Path, str]:
    """Select a persistent Chrome profile across candidate package directories.

    R1 exposed a measurement artifact: unpacking every candidate into a new folder
    silently created a fresh Chrome profile and forced re-provisioning.  R2 searches
    sibling experiment outputs before falling back to a stable ~/.vdnc-vm profile.
    The selected path is VM test infrastructure only; it is not serialized into bytecode.
    """
    env = os.environ.get("VDNC_CHROME_PROFILE")
    if env:
        return Path(env).expanduser(), "env:VDNC_CHROME_PROFILE"

    candidates: list[tuple[float, Path, str]] = []
    direct = [
        ROOT / "reproduction-055" / "chrome-native-profile",
        ROOT / "reproduction-054" / "chrome-native-profile",
        ROOT / "reproduction-053" / "chrome-native-profile",
        ROOT / "reproduction-052" / "chrome-native-profile",
        ROOT / "reproduction-051" / "chrome-native-profile",
    ]
    for q in direct:
        if q.exists():
            candidates.append((q.stat().st_mtime, q, "same-project"))

    parent = ROOT.parent
    for pattern, label in [
        ("*/reproduction-055/chrome-native-profile", "sibling-055"),
        ("*/reproduction-054/chrome-native-profile", "sibling-054"),
        ("*/reproduction-053/chrome-native-profile", "sibling-053"),
        ("*/reproduction-052/chrome-native-profile", "sibling-052"),
        ("*/reproduction-051/chrome-native-profile", "sibling-051"),
    ]:
        for q in parent.glob(pattern):
            try:
                candidates.append((q.stat().st_mtime, q, label))
            except OSError:
                pass

    if candidates:
        _mtime, q, label = max(candidates, key=lambda x: x[0])
        return q, label

    stable = Path.home() / ".vdnc-vm" / "chrome-language-model-profile"
    return stable, "stable-home-profile"


def run_live(*, allow_platform_download: bool, headless: bool, output_parent: Path) -> dict:
    executable = find_prompt_api_chrome()
    if not executable: return {"passed": False, "observation_status": "probe_unavailable", "reason": "google_chrome_not_found"}
    profile_dir, profile_source = _select_profile(output_parent); profile_dir.mkdir(parents=True, exist_ok=True)
    port = _port(); args = [executable, f"--remote-debugging-port={port}", f"--user-data-dir={profile_dir}", "--no-first-run", "--no-default-browser-check", "about:blank"]
    if headless: args.insert(-1, "--headless=new")
    stderr = tempfile.NamedTemporaryFile(prefix="vdnc055-chrome-", delete=False); stderr.close(); err_path = Path(stderr.name); err_handle = err_path.open("w")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=err_handle)
    try:
        version = _wait(port); err_handle.close()
        with _server() as base, sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            context = browser.contexts[0]; page = context.new_page(); external: list[str] = []
            page.on("request", lambda req: external.append(req.url) if not req.url.startswith(base) else None)
            page.goto(base + "/index.html", wait_until="load", timeout=30_000)
            page.wait_for_function("window.__EXP055_DISCOVERY__ !== undefined", timeout=30_000)
            discovery = page.evaluate("window.__EXP055_DISCOVERY__"); availability = discovery.get("availability", "unavailable")
            if availability in {"downloadable", "downloading"} and not allow_platform_download:
                return {"passed": False, "observation_status": "observed", "availability": availability, "reason": "platform_provisioning_pending_user_activation"}
            if availability == "unavailable":
                return {"passed": False, "observation_status": "observed", "availability": availability, "reason": discovery.get("error") or "unavailable"}
            page.click("#prepare"); page.wait_for_function("window.__EXP055_PREPARE__ !== undefined", timeout=600_000); prepare = page.evaluate("window.__EXP055_PREPARE__")
            if not prepare.get("ok"):
                return {
                    "passed": False,
                    "observation_status": "observed",
                    "availability": availability,
                    "prepare": prepare,
                    "profile_dir": str(profile_dir),
                    "profile_source": profile_source,
                    "reason": "prepare_failed",
                }

            # R2 execution-readiness attestation: availability/create success is not
            # enough.  Before leases enter the VM, a disposable independent session
            # must complete a schema-constrained challenge while the browser context
            # is offline.  This is attestation, not a retry of user work.
            context.set_offline(True)
            try:
                readiness = page.evaluate("async () => await window.exp055ReadinessChallenge()")
            finally:
                context.set_offline(False)
            if not readiness.get("ok"):
                diagnostics = page.evaluate("window.exp055Diagnostics ? window.exp055Diagnostics() : null")
                return {
                    "passed": False,
                    "observation_status": "execution_readiness_failed",
                    "availability": prepare.get("availabilityAfterCreate") or availability,
                    "reason": "offline_structured_readiness_challenge_failed",
                    "readiness_challenge": readiness,
                    "prepare": prepare,
                    "profile_dir": str(profile_dir),
                    "profile_source": profile_source,
                    "browser_diagnostics": diagnostics,
                    "program_digest": deadline_program(120_000).digest,
                    "offline_readiness_challenge": True,
                    "capability_invocations": 0,
                }

            leases = {stage: lease_for(stage, f"live-{stage}") for stage in ("left", "right", "consumer")}
            program = deadline_program(120_000)
            executor = ChromeDataflowExecutor(page, leases)
            context.set_offline(True)
            try:
                result = CapabilityDataflowVM(executor).run(program, leases)
                timeout_executor = ChromeDataflowExecutor(page, leases)
                timeout_failure = None
                timeout_started = time.monotonic()
                try:
                    CapabilityDataflowVM(timeout_executor).run(deadline_program(1), leases)
                except CapabilityDataflowError as exc:
                    timeout_failure = exc
                timeout_elapsed_ms = round((time.monotonic() - timeout_started) * 1000, 3)
            finally:
                context.set_offline(False)

            public = result.as_dict(); forbidden = {"provider", "provider_id", "model", "backend", "api_surface", "adapter_id", "opaque_handle"}
            provider_free = not (forbidden & set(public))
            diagnostics = page.evaluate("window.exp055Diagnostics ? window.exp055Diagnostics() : null")
            timeout_public = timeout_failure.as_dict() if hasattr(timeout_failure, "as_dict") else {}
            timeout_probe_passed = bool(
                timeout_failure is not None
                and "runtime_parallel_deadline_exceeded" in str(timeout_failure)
                and timeout_executor.calls == 2
                and timeout_executor.call_stages == ["left", "right"]
                and timeout_executor.deadline_adapter_calls == 1
                and timeout_public.get("verified_register_digests") == {}
            )
            passed = bool(
                result.verified
                and result.output == {"result": 7}
                and executor.calls == 3
                and executor.call_stages == ["left", "right", "consumer"]
                and executor.deadline_adapter_calls == 1
                and int((diagnostics or {}).get("maxConcurrentInvokes", 0)) >= 2
                and timeout_probe_passed
                and provider_free
            )
            page.close(); browser.close()
            return {
                "passed": passed,
                "observation_status": "observed",
                "availability": prepare.get("availabilityAfterCreate") or availability,
                "browser_version": version.get("Browser"),
                "prepare": prepare,
                "readiness_challenge": readiness,
                "offline_readiness_challenge": True,
                "profile_dir": str(profile_dir),
                "profile_source": profile_source,
                "reused_prior_profile": profile_source in {"same-project", "sibling-053", "sibling-052", "sibling-051"},
                "offline_during_all_cap_invokes": True,
                "capability_invocations": executor.calls,
                "capability_invoke_stages": executor.call_stages,
                "session_isolation_verified": bool(prepare.get("sessionIsolation")),
                "branch_overlap_observed": int((diagnostics or {}).get("maxConcurrentInvokes", 0)) >= 2,
                "deadline_adapter_used": executor.deadline_adapter_calls == 1,
                "deadline_ms": 120_000,
                "forced_timeout_probe": {
                    "passed": timeout_probe_passed,
                    "deadline_ms": 1,
                    "elapsed_ms": timeout_elapsed_ms,
                    "failure": str(timeout_failure) if timeout_failure is not None else None,
                    "capability_invocations": timeout_executor.calls,
                    "invoke_stages": timeout_executor.call_stages,
                    "consumer_invocations": timeout_executor.call_stages.count("consumer"),
                    "public_failure": timeout_public,
                },
                "browser_diagnostics": diagnostics,
                "program_digest": program.digest,
                "public_execution_result": public,
                "public_result_provider_free": provider_free,
                "external_page_requests_seen": external,
                "external_page_request_count": len(external),
                "claim_boundary": "Both branches and the join consumer executed with the browser context offline. This is page-path local-execution evidence, not packet capture of browser/OS service processes.",
            }
    except CapabilityDataflowError as e:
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
    ap = argparse.ArgumentParser(); ap.add_argument("--output", required=True); ap.add_argument("--allow-platform-download", action="store_true"); ap.add_argument("--headless", action="store_true"); args = ap.parse_args()
    out = Path(args.output); result = run_live(allow_platform_download=args.allow_platform_download, headless=args.headless, output_parent=out.parent)
    report = {"experiment": 55, "kind": "live-deadline-fenced-dataflow", "host": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()}, "result": result}
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"experiment": 55, **{k: result.get(k) for k in ("passed", "observation_status", "availability", "reason", "program_digest", "offline_readiness_challenge", "offline_during_all_cap_invokes", "capability_invocations", "branch_overlap_observed", "deadline_adapter_used", "profile_source")}}, ensure_ascii=False))

if __name__ == "__main__": main()
