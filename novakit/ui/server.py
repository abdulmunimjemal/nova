"""Nova's local window server: a JSON API over Store, Memory, Skills and Settings
plus the static single-page app in novakit/ui/web/. This file is the HTTP side; routes.py
maps each path to a call on the Backend (backend.py), which holds the data.

Security model
- Binds to 127.0.0.1 only, on a random free port written to DATA/ui.port.
- A random token (DATA/ui.token, mode 600) must be sent as the X-Nova-Token header
  on every /api/ call. Static files need no token (they hold no data).
- The Host header must be 127.0.0.1:<port> or localhost:<port> (blocks DNS rebinding),
  and a cross-site Origin on a request is refused. No CORS headers are ever sent.

Run standalone (development):
    .venv/bin/python -m novakit.ui.server --fake            # sample data
    .venv/bin/python -m novakit.ui.server                   # real modules when importable

Run inside Nova:
    from novakit.ui.server import start_server
    ui = start_server(store=store, memory=memory, skills=skills, settings=settings)
    ui.publish("state", {"state": "listening"})     # optional live hints for the window
    ...
    ui.stop()
"""

from __future__ import annotations

import argparse
import hmac
import itertools
import json
import mimetypes
import secrets
import sys
import threading
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novakit.ui import control, routes  # noqa: E402
from novakit.ui.api_errors import ApiError, BadRequest  # noqa: E402
from novakit.ui.backend import Backend  # noqa: E402

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_BODY = 256 * 1024


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    ui: "UIServer"

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, TimeoutError)):
            return  # a window closed mid-request; nothing to report
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server: _HTTPServer
    protocol_version = "HTTP/1.1"
    server_version = "Nova"
    sys_version = ""

    def log_message(self, fmt, *args):  # quiet; never log requests
        return

    # -- plumbing --------------------------------------------------------------
    def _send(self, status, body: bytes, ctype: str, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=HTTPStatus.OK):
        self._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, status, message):
        self._json({"ok": False, "error": message}, status)

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").strip().lower()
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin or origin == "null":
            return origin is None or self.command == "GET"
        port = self.server.server_address[1]
        return origin.lower() in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _token_ok(self) -> bool:
        sent = self.headers.get("X-Nova-Token") or ""
        return hmac.compare_digest(sent.encode(), self.server.ui.token.encode())

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise BadRequest("Request too large.")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            obj = json.loads(raw)
        except ValueError:
            raise BadRequest("Body must be JSON.") from None
        if not isinstance(obj, dict):
            raise BadRequest("Body must be a JSON object.")
        return obj

    # -- verbs -----------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    do_PUT = do_PATCH

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        if self.client_address[0] not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return self._error(HTTPStatus.FORBIDDEN, "Local connections only.")
        if not self._host_ok():
            return self._error(HTTPStatus.FORBIDDEN, "Unexpected host.")
        url = urlsplit(self.path)
        path = unquote(url.path)
        if not path.startswith("/api/"):
            if method != "GET":
                return self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Not allowed.")
            return self._static(path)
        if not self._origin_ok():
            return self._error(HTTPStatus.FORBIDDEN, "Cross-site requests are not allowed.")
        if not self._token_ok():
            return self._error(HTTPStatus.UNAUTHORIZED, "Missing or wrong token.")
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            body = self._body() if method in ("POST", "PATCH", "DELETE") else {}
            parts = [p for p in path.split("/") if p][1:]  # drop "api"
            result = routes.answer(self.server.ui.backend, method, parts, query, body)
        except ApiError as exc:
            return self._error(exc.status, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Something went wrong: {type(exc).__name__}")
        if result is routes.NOT_FOUND:
            return self._error(HTTPStatus.NOT_FOUND, "No such endpoint.")
        self._json(result)

    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        target = (WEB_DIR / path.lstrip("/")).resolve()
        if not target.is_relative_to(WEB_DIR.resolve()) or not target.is_file():
            return self._error(HTTPStatus.NOT_FOUND, "Not found.")
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        csp = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
               "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
               "frame-ancestors 'none'; form-action 'none'")
        self._send(HTTPStatus.OK, target.read_bytes(), ctype, {"Content-Security-Policy": csp})


class UIServer:
    """The window's HTTP server. start() runs it on a background thread."""

    def __init__(self, backend: Backend, port: int = 0, write_files: bool = True):
        self.backend = backend
        self.token = secrets.token_urlsafe(32)
        self.httpd = _HTTPServer(("127.0.0.1", port), Handler)
        self.httpd.ui = self
        self.port = self.httpd.server_address[1]
        self.write_files = write_files
        self._thread = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def window_url(self, native: bool = False, section: str | None = None) -> str:
        """URL for the window. The token travels in the fragment, which is never sent to the server."""
        qs = "?native=1" if native else ""
        frag = f"#token={self.token}"
        if section:
            frag += f"&section={section}"
        return self.url + qs + frag

    def start(self) -> "UIServer":
        if self.write_files:
            d = control.data_dir()
            control.write_private(d / "ui.token", self.token)
            control.write_private(d / "ui.port", str(self.port))
        self.backend.start_watching()
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.3},
                                        name="ui-server", daemon=True)
        self._thread.start()
        return self

    def publish(self, kind: str, data=None) -> int:
        """Tell open windows something happened. kind: state | message | notice | task | memory | ..."""
        return self.backend.publish(kind, data)

    def stop(self):
        self.backend.stop_watching()
        with self.backend.cond:
            self.backend.version += 1
            self.backend.cond.notify_all()
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread:
            self._thread.join(timeout=2)
        if self.write_files:
            d = control.data_dir()
            try:
                if (d / "ui.token").read_text().strip() == self.token:
                    (d / "ui.token").unlink(missing_ok=True)
                    (d / "ui.port").unlink(missing_ok=True)
            except OSError:
                pass


def start_server(store=None, memory=None, skills=None, settings=None, *, fake=False, port=0,
                 write_files=True) -> UIServer:
    """Start the window server. With no modules given, loads them (or sample data)."""
    if fake:
        backend = Backend.fake_backend()
    elif any(x is not None for x in (store, memory, skills, settings)):
        sources = {k: ("real" if v is not None else "missing") for k, v in
                   dict(store=store, memory=memory, skills=skills, settings=settings).items()}
        backend = Backend(store, memory, skills, settings, sources=sources, data_dir_path=control.data_dir())
    else:
        backend = Backend.auto()
    return UIServer(backend, port=port, write_files=write_files).start()


def read_connection() -> tuple[int, str] | None:
    """(port, token) of a running server, from DATA/ui.port and DATA/ui.token."""
    d = control.data_dir()
    try:
        return int((d / "ui.port").read_text().strip()), (d / "ui.token").read_text().strip()
    except (OSError, ValueError):
        return None


def _fake_live(backend: Backend, every: float):
    """Development only: make sample data change so live updates can be seen."""
    lines = itertools.cycle([
        ("state", {"state": "listening"}), ("state", {"state": "thinking"}), ("state", {"state": "speaking"}),
        ("state", {"state": "sleeping"}),
    ])
    st = backend.store
    while True:
        time.sleep(every)
        kind, data = next(lines)
        backend.publish(kind, data)
        if data["state"] == "speaking":
            sid = st.recent_sessions(1)[0]["id"]
            st.add_message(sid, "nova", f"(Sample) It's {datetime.now():%H:%M}. Nothing new since the last check.")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Nova window server (local only)")
    ap.add_argument("--fake", action="store_true", help="use built-in sample data")
    ap.add_argument("--port", type=int, default=0, help="port (default: a random free port)")
    ap.add_argument("--fake-live", type=float, default=0, metavar="SECONDS",
                    help="with --fake: change sample data every N seconds")
    ap.add_argument("--no-files", action="store_true", help="do not write ui.port and ui.token")
    args = ap.parse_args(argv)
    backend = Backend.fake_backend() if args.fake else Backend.auto()
    srv = UIServer(backend, port=args.port, write_files=not args.no_files).start()
    print(f"Nova window server on {srv.url} (sample data: {backend.fake})", flush=True)
    print(f"Open: {srv.window_url()}", flush=True)
    if args.fake_live and backend.fake:
        threading.Thread(target=_fake_live, args=(backend, args.fake_live), daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
