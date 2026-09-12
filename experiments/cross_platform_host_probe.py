from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path

from experiments.cross_platform_capability_fixture import portable_request
from experiments.native_platform_probe import probe_apple, probe_browser


def os_family() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform


def summarize_backend_records(browser: dict, apple: dict, *, host_os: str | None = None) -> list[dict]:
    """Never silently drop a platform candidate merely because its probe failed."""
    records: list[dict] = []

    lang = browser.get("discovery", {}).get("chromeLanguageModel", {})
    initial_availability = lang.get("availability") if browser.get("available") else browser.get("reason", "probe_unavailable")
    prepare = browser.get("prepare") or {}
    final_availability = prepare.get("availabilityAfterCreate") or initial_availability
    if browser.get("offline_challenge_passed"):
        provisioning_state = "ready_verified"
    elif initial_availability in {"downloadable", "downloading"} and not browser.get("allow_platform_download"):
        provisioning_state = "provisionable_pending_user_activation"
    elif prepare.get("ok") and final_availability == "available":
        provisioning_state = "provisioned_challenge_failed"
    elif initial_availability in {"downloadable", "downloading"} and browser.get("allow_platform_download"):
        provisioning_state = "provisioning_attempted_not_verified"
    else:
        provisioning_state = "not_ready"
    records.append({
        "backend_family": "chrome-language-model",
        "observation_status": browser.get("observation_status", "unknown"),
        "probe_available": bool(browser.get("available")),
        "availability": final_availability,
        "initial_availability": initial_availability,
        "provisioning_state": provisioning_state,
        "api_present": lang.get("apiPresent"),
        "discovery_error": lang.get("error"),
        "platform_download_allowed": bool(browser.get("allow_platform_download")),
        "platform_prepare": prepare or None,
        "live_challenge_executed": browser.get("challenge") is not None,
        "live_challenge_passed": bool(browser.get("offline_challenge_passed")),
        "offline_evidence": bool(browser.get("offline_challenge_passed")),
        "remote_inference_requests_observed": browser.get("external_page_request_count"),
        "rejection_reason": None if browser.get("offline_challenge_passed") else (
            lang.get("error") or browser.get("reason") or (
                "platform_provisioning_pending_user_activation" if provisioning_state == "provisionable_pending_user_activation"
                else f"availability={final_availability or 'unknown'}"
            )
        ),
        "claim_boundary": browser.get("claim_boundary"),
    })

    if (host_os or os_family()) == "macos":
        p = apple.get("probe", {})
        records.append({
            "backend_family": "apple-foundation-models",
            "observation_status": apple.get("observation_status", "unknown"),
            "probe_available": bool(apple.get("available")),
            "availability": p.get("availability") if apple.get("available") else apple.get("reason", "probe_unavailable"),
            "api_present": p.get("api_present") if apple.get("available") else None,
            "unavailable_reason": p.get("unavailable_reason"),
            "live_challenge_executed": bool(p.get("challenge_executed")),
            "live_challenge_passed": bool(p.get("challenge_passed")),
            "offline_evidence": False,
            "remote_inference_requests_observed": None,
            "rejection_reason": None if p.get("challenge_passed") else (
                p.get("challenge_error") or p.get("unavailable_reason") or apple.get("reason") or "challenge_not_passed"
            ),
            "claim_boundary": apple.get("claim_boundary"),
        })
    return records


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--allow-platform-download", action="store_true")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    request = portable_request()
    host = os_family()
    out = Path(args.output)
    browser_profile = out.parent / "chrome-native-profile"
    browser = probe_browser(
        allow_platform_download=args.allow_platform_download,
        headless=args.headless,
        profile_dir=browser_profile,
    )
    apple = probe_apple() if host == "macos" else {"available": False, "observation_status": "not_applicable", "reason": "not_macos"}
    backends = summarize_backend_records(browser, apple, host_os=host)
    conformant = [r for r in backends if r["live_challenge_passed"]]

    report = {
        "experiment": 50,
        "revision": "R3-apple-probe-corrected",
        "kind": "cross-platform-live-host-record",
        "host": {
            "os_family": host,
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "portable_request": request.as_dict(),
        "contract_digest": request.contract_digest,
        "semantic_profile_id": request.semantic_profile_id,
        "backends": backends,
        "conformance_passed": bool(conformant),
        "conformant_backend_count": len(conformant),
        "raw": {"browser": browser, "apple": apple},
        "methodology_correction": {
            "playwright_native_launch_removed": True,
            "reason": (
                "Playwright's Chromium launch defaults can disable component updates/background networking; "
                "the Chrome built-in model path is now launched as a native Chrome process with a dedicated persistent profile and attached over CDP."
            ),
            "silent_backend_drop_removed": True,
        },
        "claim_boundary": (
            "A host record proves only adapters/challenges actually executed on that host. "
            "Probe failure is evidence about the measurement path, not proof that the platform lacks the capability. "
            "Cross-platform portability requires >=2 distinct OS families with the same contract digest/profile and passing live challenges."
        ),
    }
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "experiment": 50,
        "revision": report["revision"],
        "os_family": host,
        "contract_digest": request.contract_digest,
        "semantic_profile_id": request.semantic_profile_id,
        "conformance_passed": report["conformance_passed"],
        "conformant_backend_count": len(conformant),
        "backends": [{
            "backend_family": r["backend_family"],
            "observation_status": r.get("observation_status"),
            "availability": r.get("availability"),
            "rejection_reason": r.get("rejection_reason"),
            "passed": r["live_challenge_passed"],
        } for r in backends],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
