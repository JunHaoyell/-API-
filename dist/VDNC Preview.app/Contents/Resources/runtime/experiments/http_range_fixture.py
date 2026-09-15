from __future__ import annotations

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Callable


@dataclass(frozen=True)
class ResponseSpec:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)


Behavior = Callable[[int, str, dict[str, str]], ResponseSpec]


class LocalHTTPFixture:
    """Small real HTTP server used only by experiment-030 fault injection."""

    def __init__(self, behavior: Behavior):
        self.behavior = behavior
        self.requests: list[dict[str, object]] = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                headers = {k.lower(): v for k, v in self.headers.items()}
                index = len(fixture.requests)
                fixture.requests.append({"path": self.path, "headers": headers})
                spec = fixture.behavior(index, self.path, headers)
                self.send_response(spec.status)
                sent = {k.lower() for k in spec.headers}
                for key, value in spec.headers.items():
                    self.send_header(key, value)
                if "content-length" not in sent:
                    self.send_header("Content-Length", str(len(spec.body)))
                self.send_header("Connection", "close")
                self.end_headers()
                if spec.body:
                    self.wfile.write(spec.body)
                    self.wfile.flush()
                self.close_connection = True

            def log_message(self, fmt, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def url(self, path: str = "/artifact") -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}{path}"
