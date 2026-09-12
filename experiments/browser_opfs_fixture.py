from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from experiments.onnxruntime_engine_fixture import onnx_model_bytes

ROOT = Path(__file__).resolve().parents[1]
BROWSER_ROOT = ROOT / "browser" / "experiment048"
NODE_MODULES = BROWSER_ROOT / "node_modules"
ORT_DIST = NODE_MODULES / "onnxruntime-web" / "dist"


def model_descriptor() -> dict[str, object]:
    payload = onnx_model_bytes()
    return {
        "cacheName": "vdnc-exp048-model.onnx",
        "modelSize": len(payload),
        "modelSha256": hashlib.sha256(payload).hexdigest(),
        "defaultInput": [101 / 65535.0, 7592 / 65535.0, 2088 / 65535.0, 102 / 65535.0],
    }


def find_browser_executable() -> str | None:
    override = os.environ.get("EXP048_BROWSER")
    candidates: list[str] = []
    if override:
        candidates.append(override)
    system = platform.system().lower()
    if system == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ])
    elif system == "windows":
        local = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("PROGRAMFILES", "")
        program_files_x86 = os.environ.get("PROGRAMFILES(X86)", "")
        candidates.extend([
            str(Path(local) / "Google/Chrome/Application/chrome.exe"),
            str(Path(program_files) / "Google/Chrome/Application/chrome.exe"),
            str(Path(program_files_x86) / "Microsoft/Edge/Application/msedge.exe"),
        ])
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for item in candidates:
        if item and Path(item).is_file():
            return item
    return None


def ort_web_package_version() -> str | None:
    package = NODE_MODULES / "onnxruntime-web" / "package.json"
    if not package.exists():
        return None
    try:
        return str(json.loads(package.read_text("utf-8"))["version"])
    except Exception:
        return None


@dataclass
class BrowserFixtureState:
    requests: list[str] = field(default_factory=list)
    model_requests: int = 0
    remote_inference_requests: int = 0

    def reset(self) -> None:
        self.requests.clear()
        self.model_requests = 0
        self.remote_inference_requests = 0


class BrowserFixtureServer:
    def __init__(self) -> None:
        self.state = BrowserFixtureState()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("server not started")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "BrowserFixtureServer":
        state = self.state
        model = onnx_model_bytes()
        config = model_descriptor()

        class Handler(BaseHTTPRequestHandler):
            server_version = "VDNCExp048/1"

            def log_message(self, *_args) -> None:
                return

            def _headers(self, status: int, content_type: str, length: int | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Cross-Origin-Opener-Policy", "same-origin")
                self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                if length is not None:
                    self.send_header("Content-Length", str(length))
                self.end_headers()

            def _bytes(self, status: int, content_type: str, payload: bytes) -> None:
                self._headers(status, content_type, len(payload))
                self.wfile.write(payload)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                state.requests.append(self.path)
                if parsed.path == "/model.onnx":
                    state.model_requests += 1
                    source = parse_qs(parsed.query).get("source", ["good"])[0]
                    if source == "offline":
                        self._bytes(503, "text/plain; charset=utf-8", b"source unavailable")
                        return
                    payload = model
                    if source == "corrupt":
                        damaged = bytearray(payload)
                        damaged[-1] ^= 0x01
                        payload = bytes(damaged)
                    elif source == "truncated":
                        payload = payload[:-11]
                    elif source != "good":
                        self._bytes(400, "text/plain; charset=utf-8", b"unknown source mode")
                        return
                    self._bytes(200, "application/onnx", payload)
                    return

                if parsed.path == "/api/infer":
                    state.remote_inference_requests += 1
                    self._bytes(500, "application/json", b'{"error":"remote inference forbidden in experiment 048"}')
                    return

                if parsed.path == "/config.js":
                    payload = ("window.EXP048_CONFIG = " + json.dumps(config, separators=(",", ":")) + ";\n").encode("utf-8")
                    self._bytes(200, "text/javascript; charset=utf-8", payload)
                    return

                if parsed.path == "/" or parsed.path == "/index.html":
                    payload = (BROWSER_ROOT / "index.html").read_bytes()
                    self._bytes(200, "text/html; charset=utf-8", payload)
                    return

                if parsed.path == "/app.js":
                    payload = (BROWSER_ROOT / "app.js").read_bytes()
                    self._bytes(200, "text/javascript; charset=utf-8", payload)
                    return

                if parsed.path.startswith("/vendor/"):
                    relative = parsed.path[len("/vendor/"):]
                    candidate = (ORT_DIST / relative).resolve()
                    try:
                        candidate.relative_to(ORT_DIST.resolve())
                    except ValueError:
                        self._bytes(403, "text/plain; charset=utf-8", b"forbidden")
                        return
                    if not candidate.is_file():
                        self._bytes(404, "text/plain; charset=utf-8", b"missing vendor asset")
                        return
                    content_type = "application/wasm" if candidate.suffix == ".wasm" else "text/javascript; charset=utf-8"
                    self._bytes(200, content_type, candidate.read_bytes())
                    return

                self._bytes(404, "text/plain; charset=utf-8", b"not found")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._server = None
        self._thread = None

    def __enter__(self) -> "BrowserFixtureServer":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.close()


__all__ = [
    "BROWSER_ROOT", "NODE_MODULES", "ORT_DIST", "BrowserFixtureServer",
    "find_browser_executable", "model_descriptor", "ort_web_package_version",
]
