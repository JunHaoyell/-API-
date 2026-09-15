from __future__ import annotations

import fcntl
import hmac
import json
import os
import secrets
import socket
import socketserver
import struct
import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from .app_sessions import AppSessionError, DurableAppSessionStore
from .capability_dataflow import CapabilityDataflowExecutionResult, CapabilityDataflowProgram


class AppIPCError(RuntimeError):
    pass


PROTOCOL = "vdnc.app-ipc/1"
MAX_REQUEST = 1_048_576


def _peer_uid(sock: socket.socket) -> int | None:
    if hasattr(sock, "getpeereid"):
        return int(sock.getpeereid()[0])
    if hasattr(socket, "SO_PEERCRED"):
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
        return int(uid)
    return None


class _ThreadingUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class LocalAppIPCServer:
    def __init__(
        self,
        root: str | Path,
        runner: Callable[[CapabilityDataflowProgram, Callable[[str], None]], CapabilityDataflowExecutionResult],
        intent_compiler: Callable[[Mapping[str, Any]], CapabilityDataflowProgram] | None = None,
    ):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True); os.chmod(self.root, 0o700)
        self.socket_path = self.root / "vdnc.sock"
        self.token_path = self.root / "ipc-token"
        self.lock_path = self.root / "writer.lock"
        self._lock_handle = self.lock_path.open("a+b"); os.chmod(self.lock_path, 0o600)
        try:
            fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lock_handle.close()
            raise AppIPCError("app_ipc_writer_already_active") from exc
        if self.token_path.exists():
            self.token = self.token_path.read_text("ascii").strip()
        else:
            self.token = secrets.token_hex(32)
            fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(self.token + "\n"); handle.flush(); os.fsync(handle.fileno())
        os.chmod(self.token_path, 0o600)
        self.store = DurableAppSessionStore(self.root)
        self.runner = runner
        self.intent_compiler = intent_compiler
        self.socket_path.unlink(missing_ok=True)
        owner = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                if _peer_uid(self.request) not in {None, os.getuid()}:
                    return
                raw = self.rfile.readline(MAX_REQUEST + 1)
                if len(raw) > MAX_REQUEST or not raw.endswith(b"\n"):
                    self._reply(None, False, error="request_size_or_framing_invalid"); return
                request = None
                try:
                    request = json.loads(raw)
                    result = owner._dispatch(request)
                except Exception as exc:
                    error = str(exc) if isinstance(exc, (AppIPCError, AppSessionError)) else type(exc).__name__
                    self._reply(request.get("id") if isinstance(request, Mapping) else None, False, error=error)
                else:
                    self._reply(request["id"], True, result=result)

            def _reply(self, request_id, ok, *, result=None, error=None):
                body = {"version": PROTOCOL, "id": request_id, "ok": ok}
                body["result" if ok else "error"] = result if ok else error
                self.wfile.write(json.dumps(body, sort_keys=True, separators=(",", ":")).encode() + b"\n")

        self._server = _ThreadingUnixServer(str(self.socket_path), Handler)
        os.chmod(self.socket_path, 0o600)
        self._thread: threading.Thread | None = None

    def _dispatch(self, request: Any) -> dict[str, Any]:
        if not isinstance(request, Mapping) or set(request) != {"version", "id", "token", "method", "params"}:
            raise AppIPCError("request_shape_invalid")
        if request["version"] != PROTOCOL or not isinstance(request["id"], str):
            raise AppIPCError("request_header_invalid")
        if not isinstance(request["token"], str) or not hmac.compare_digest(request["token"], self.token):
            raise AppIPCError("authentication_failed")
        method, params = request["method"], request["params"]
        if not isinstance(params, Mapping): raise AppIPCError("params_invalid")
        if method == "submit" and set(params) == {"program", "idempotency_key"}:
            return self.store.submit(CapabilityDataflowProgram.from_dict(params["program"]), idempotency_key=params["idempotency_key"])
        if method == "submit_intent" and set(params) == {"intent", "idempotency_key"}:
            if self.intent_compiler is None or not isinstance(params["intent"], Mapping):
                raise AppIPCError("intent_compiler_unavailable")
            return self.store.submit(
                self.intent_compiler(params["intent"]),
                idempotency_key=params["idempotency_key"],
            )
        if method in {"get", "cancel", "run"} and set(params) == {"task_id"}:
            if method == "get": return self.store.get(params["task_id"])
            if method == "cancel": return self.store.cancel(params["task_id"])
            return self.store.run_cooperative(params["task_id"], self.runner)
        raise AppIPCError("method_or_params_invalid")

    def start(self) -> None:
        if self._thread is not None: return
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="vdnc-app-ipc")
        self._thread.start()

    def close(self) -> None:
        if self._thread is not None:
            self._server.shutdown(); self._thread.join(timeout=5)
        self._server.server_close(); self.socket_path.unlink(missing_ok=True)
        fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN); self._lock_handle.close()

    def __enter__(self): self.start(); return self
    def __exit__(self, *_args): self.close()


class LocalAppIPCClient:
    def __init__(self, root: str | Path, *, token: str | None = None):
        self.root = Path(root); self.socket_path = self.root / "vdnc.sock"
        self.token = token if token is not None else (self.root / "ipc-token").read_text("ascii").strip()

    def call(self, method: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        request = {"version": PROTOCOL, "id": secrets.token_hex(8), "token": self.token, "method": method, "params": dict(params)}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(str(self.socket_path)); sock.sendall(json.dumps(request, separators=(",", ":")).encode() + b"\n")
            raw = sock.makefile("rb").readline(MAX_REQUEST + 1)
        response = json.loads(raw)
        if not response.get("ok"): raise AppIPCError(str(response.get("error")))
        return response["result"]
