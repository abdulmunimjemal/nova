"""Local control channel between the menu bar, the Nova window and Nova itself.

A tiny line protocol over a Unix domain socket that only this user can open
(socket file mode 600 inside DATA, which is itself private to the user).

    client connects
    client sends one JSON object followed by "\\n"
    server replies with one JSON object followed by "\\n"
    (the client may send more lines on the same connection; each gets one reply)
    client closes

Every request has a "cmd" key. Every reply has an "ok" key, plus "error" (plain
English) when ok is false. See novakit/ui/README.md for the commands.

Nova side:

    from novakit.ui.control import ControlServer
    def handle(cmd: dict) -> dict:
        if cmd["cmd"] == "status":
            return {"ok": True, "listening": True, "state": "sleeping"}
        ...
    server = ControlServer(handle).start()      # default path DATA/control.sock
    ...
    server.stop()

Client side:

    from novakit.ui.control import send
    send({"cmd": "brief_now"})                  # -> {"ok": True} or {"ok": False, "error": ...}
"""

from __future__ import annotations

import json
import os
import socket
import stat
import threading
from pathlib import Path
from typing import Callable
from novakit.core import paths

MAX_LINE = 64 * 1024


def data_dir() -> Path:
    """DATA folder. NOVA_DATA_DIR overrides it (tests, development)."""
    path = paths.data_dir()
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def write_private(path: Path, text: str):
    """Replace a file in one step, readable by this user only."""
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def nova_socket_path() -> Path:
    """Nova listens here for commands from the menu bar and the window."""
    return data_dir() / "control.sock"


def menubar_socket_path() -> Path:
    """The menu bar listens here for commands from Nova (for example: open the window)."""
    return data_dir() / "menubar.sock"


class ControlServer:
    """Serve JSON-line commands on a Unix socket. handler(cmd: dict) -> dict.

    The handler runs on a short-lived worker thread per connection, so it must be
    thread safe. If it raises, the client gets {"ok": false, "error": "..."}.
    If it returns None, the client gets {"ok": true}.
    """

    def __init__(self, handler: Callable[[dict], dict | None], path: str | os.PathLike | None = None):
        self.handler = handler
        self.path = Path(path) if path else nova_socket_path()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- lifecycle -------------------------------------------------------------
    def start(self) -> "ControlServer":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() or self.path.is_symlink():
            if _socket_alive(self.path):
                raise RuntimeError(f"Another process is already listening on {self.path}")
            self.path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)  # socket file created as 600
        try:
            sock.bind(str(self.path))
        finally:
            os.umask(old_umask)
        os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
        sock.listen(16)
        sock.settimeout(0.5)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name=f"control:{self.path.name}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError:
            pass

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # -- internals ---------------------------------------------------------------
    def _serve(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        conn.settimeout(10)
        try:
            with conn, conn.makefile("rb") as rfile:
                while True:
                    raw = rfile.readline(MAX_LINE + 1)
                    if not raw:
                        return
                    if len(raw) > MAX_LINE:
                        conn.sendall(_encode({"ok": False, "error": "Message too long."}))
                        return
                    raw = raw.strip()
                    if not raw:
                        continue
                    conn.sendall(_encode(self._dispatch(raw)))
        except (OSError, ValueError):
            return

    def _dispatch(self, raw: bytes) -> dict:
        try:
            cmd = json.loads(raw)
        except ValueError:
            return {"ok": False, "error": "That was not valid JSON."}
        if not isinstance(cmd, dict) or not isinstance(cmd.get("cmd"), str):
            return {"ok": False, "error": "Each message needs a \"cmd\" string."}
        try:
            reply = self.handler(cmd)
        except Exception as exc:  # the handler's problem, reported to the caller
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if reply is None:
            return {"ok": True}
        if not isinstance(reply, dict):
            return {"ok": True, "result": reply}
        reply.setdefault("ok", True)
        return reply


def _encode(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def _socket_alive(path: Path) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.3)
    try:
        s.connect(str(path))
        return True
    except OSError:
        return False
    finally:
        s.close()


def send(cmd: dict, path: str | os.PathLike | None = None, timeout: float = 2.0) -> dict:
    """Send one command and return the reply. Never raises: problems come back as
    {"ok": False, "error": "...", "unreachable": True} when nobody is listening."""
    target = Path(path) if path else nova_socket_path()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(target))
    except OSError:
        s.close()
        return {"ok": False, "unreachable": True, "error": "Nova is not running."}
    try:
        s.sendall(_encode(cmd))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > MAX_LINE * 4:
                break
        if not buf.strip():
            return {"ok": False, "error": "Nova closed the connection without an answer."}
        reply = json.loads(buf)
        return reply if isinstance(reply, dict) else {"ok": False, "error": "Unexpected reply."}
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"Could not talk to Nova: {exc}"}
    finally:
        s.close()
