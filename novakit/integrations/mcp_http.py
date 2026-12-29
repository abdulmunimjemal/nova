"""The MCP server over HTTP inside Nova, and the stdio bridge an MCP client runs to reach it."""
from __future__ import annotations

import hmac
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import urlsplit
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.brain.providers.http import is_loopback  # noqa: E402
from novakit.integrations.mcp_core import (
    DEFAULT_PORT,
    MAX_BODY,
    McpCore,
    valid_token,
)


# ------------------------------------------------------------------ HTTP transport
class McpHttpServer:
    """127.0.0.1 only. POST /mcp with Authorization: Bearer <token>."""

    def __init__(self, core: McpCore, token: str, host: str = "127.0.0.1", port: int = DEFAULT_PORT, log=None):
        if host != "127.0.0.1":
            raise ValueError("MCP HTTP requires 127.0.0.1")
        if not valid_token(token):
            raise ValueError("the MCP token must be 32+ printable ASCII characters, no spaces")
        self.core, self.host, self.port = core, host, port
        self._expected = ("Bearer " + token).encode()
        self.log = log or (lambda m: None)
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def _handler(self):
        server = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "nova-mcp"
            sys_version = ""

            def log_message(self, *a):   # quiet: requests may carry the token
                pass

            def _send(self, code: int, body: bytes = b"", ctype: str = "application/json", extra=None):
                self.send_response(code)
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                if body:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _allowed(self) -> bool:
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
                if not is_loopback(host):
                    self._send(403)
                    return False
                origin = self.headers.get("Origin")
                if origin and not is_loopback(urlsplit(origin).hostname or ""):
                    self._send(403)
                    return False
                vals = [v.encode("latin-1", "replace") for k, v in self.headers.items() if k.lower() == "authorization"]
                if len(vals) != 1 or not hmac.compare_digest(vals[0], server._expected):
                    self._send(401, extra={"WWW-Authenticate": "Bearer"})
                    return False
                return True

            def do_GET(self):
                if self._allowed():
                    self._send(405, extra={"Allow": "POST"})

            def do_DELETE(self):
                if self._allowed():
                    self._send(405, extra={"Allow": "POST"})

            def do_POST(self):
                if self.path.split("?", 1)[0] not in ("/mcp", "/mcp/"):
                    self._send(404)
                    return
                if not self._allowed():
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > MAX_BODY:
                    self._send(413)
                    return
                try:
                    msg = json.loads(self.rfile.read(n) or b"null")
                except ValueError:
                    self._send(400, json.dumps({"jsonrpc": "2.0", "id": None,
                                                "error": {"code": -32700, "message": "Parse error"}}).encode())
                    return
                reply = server.core.handle(msg)
                if reply is None:
                    self._send(202)
                else:
                    self._send(200, json.dumps(reply).encode())

        return H

    def start(self) -> "McpHttpServer":
        self.httpd = ThreadingHTTPServer((self.host, self.port), self._handler())
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="nova-mcp")
        self.thread.start()
        self.log(f"(MCP server on 127.0.0.1:{self.port})")
        return self

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


# ------------------------------------------------------------------ stdio bridge
def stdio_bridge(port: int, token: str, stdin=None, stdout=None, post: Callable | None = None) -> None:
    """Newline-delimited JSON-RPC on stdio, forwarded to the running Nova over loopback HTTP."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    url = f"http://127.0.0.1:{port}/mcp"

    def _post(body: bytes):
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy
        with opener.open(req, timeout=120) as r:
            return r.read()

    post = post or _post
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                     "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            stdout.flush()
            continue
        try:
            body = post(line.encode())
            reply = json.loads(body) if body else None
        except Exception:
            mid = msg.get("id") if isinstance(msg, dict) else None
            reply = None if isinstance(msg, dict) and "id" not in msg else {
                "jsonrpc": "2.0", "id": mid,
                "error": {"code": -32000, "message": "Nova is not running, or its MCP server is off (setting mcp.enabled)"}}
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
