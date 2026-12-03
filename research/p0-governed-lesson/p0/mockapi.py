"""Local HTTP server wrapping MockAPI. Binds 127.0.0.1 on an ephemeral port."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from .quirks import MockAPI
from .spec import TaskSpec


class _Handler(BaseHTTPRequestHandler):
    api: MockAPI  # set on subclass

    def log_message(self, *a):  # silence
        pass

    def _go(self, method: str):
        u = urlsplit(self.path)
        query = dict(parse_qsl(u.query))
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        headers = {k.lower(): v for k, v in self.headers.items()}
        status, extra, payload = self.api.handle(method, u.path, query, headers, body)
        out = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")


class MockServer:
    """Context manager: `with MockServer(spec, "prod") as s: s.base_url ...`"""

    def __init__(self, spec: TaskSpec, mode: str):
        self.api = MockAPI(spec, mode)
        handler = type("H", (_Handler,), {"api": self.api})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
