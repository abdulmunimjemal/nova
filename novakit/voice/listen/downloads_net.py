"""Fetching over HTTP: where a file comes from, the connection and its retries, and the crew that fills one file piece by piece."""
from __future__ import annotations

import http.client
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from novakit.voice.listen import downloads_plan


# ------------------------------------------------------------------------------------------ transport
@dataclass
class Source:
    """Where a file's bytes come from: the address after redirects, its size, and whether it answers ranges."""
    url: str
    size: int | None
    ranges: bool


def resolve(url: str, timeout: float | None = None) -> Source:
    """Follow the redirects once (Hugging Face sends each file to a signed CDN address) with a 1-byte range
    request: 206 means the server answers ranges, and its Content-Range carries the size."""
    req = urllib.request.Request(url, headers={"User-Agent": downloads_plan.UA, "Range": "bytes=0-0",
                                               "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=timeout or downloads_plan.TIMEOUT_S) as r:
        if r.status == 206:
            tail = (r.headers.get("Content-Range") or "").rsplit("/", 1)[-1].strip()
            return Source(r.geturl(), int(tail) if tail.isdigit() else None, True)
        length = (r.headers.get("Content-Length") or "").strip()
        return Source(r.geturl(), int(length) if length.isdigit() else None, False)


def _https_proxy(host: str) -> str | None:
    try:
        proxy = urllib.request.getproxies().get("https")
        return proxy if proxy and not urllib.request.proxy_bypass(host) else None
    except Exception:
        return None


class Conn:
    """One worker's keep-alive connection: every range request after the first skips the TLS handshake.
    It reconnects by itself when the server closed it, and when an address moves to another host."""

    def __init__(self, timeout: float | None = None):
        self.timeout = timeout or downloads_plan.TIMEOUT_S
        self._c: http.client.HTTPConnection | None = None
        self._key: tuple | None = None
        self.reused = False          # the next request goes over a connection that already served one

    def _open(self, u: urllib.parse.SplitResult) -> http.client.HTTPConnection:
        key = (u.scheme, u.hostname, u.port)
        if self._c is not None and self._key == key:
            return self._c
        self.close()
        if u.scheme == "https":
            proxy = _https_proxy(u.hostname or "")
            if proxy:
                p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
                c = http.client.HTTPSConnection(p.hostname, p.port or 80, timeout=self.timeout)
                c.set_tunnel(u.hostname, u.port or 443)
            else:
                c = http.client.HTTPSConnection(u.hostname, u.port, timeout=self.timeout)
        elif u.scheme == "http":
            c = http.client.HTTPConnection(u.hostname, u.port, timeout=self.timeout)
        else:
            raise downloads_plan.DownloadError(f"Nova cannot download from {u.scheme or 'that'} addresses.")
        self._c, self._key = c, key
        return c

    def get(self, url: str, start: int = 0, end: int | None = None) -> http.client.HTTPResponse:
        """GET bytes start..end (inclusive), or the whole file when end is None."""
        u = urllib.parse.urlsplit(url)
        c = self._open(u)
        self.reused = c.sock is not None
        headers = {"User-Agent": downloads_plan.UA, "Accept-Encoding": "identity"}
        if end is not None:
            headers["Range"] = f"bytes={start}-{end}"
        c.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""), headers=headers)
        return c.getresponse()

    def close(self) -> None:
        if self._c is not None:
            try:
                self._c.close()
            except Exception:
                pass
        self._c, self._key = None, None


class _Transient(Exception):
    """The network dropped or the server is busy: wait, then try again."""


class _Expired(Exception):
    """The signed address ran out (401, 403, 410) or moved: resolve it again."""

    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


class _NoRange(Exception):
    """The server sends the whole file whatever range was asked for."""


NET_ERRORS = (OSError, http.client.HTTPException)      # urllib.error.URLError, timeouts and resets are OSErrors


def _http_problem(code: int, name: str) -> Exception:
    if code in (408, 429) or 500 <= code < 600:
        return _Transient(f"HTTP {code}")
    if code in (401, 403, 410) or 300 <= code < 400:
        return _Expired(code)
    return downloads_plan.DownloadError(f"The server refused the download of {name} (HTTP {code}). Try again later.")


class _Crew:
    """Counts the connections at work and the ones that cannot get through. When every one of them is
    stuck, the download is waiting for the internet."""

    def __init__(self, on_wait: Callable[[bool], None]):
        self.on_wait = on_wait
        self._lock = threading.Lock()
        self._active: set = set()
        self._stuck: set = set()
        self._told = False

    def _tell(self) -> None:
        waiting = bool(self._active) and self._stuck >= self._active
        if waiting != self._told:
            self._told = waiting
            try:
                self.on_wait(waiting)
            except Exception:
                pass

    def join(self, who) -> None:
        with self._lock:
            self._active.add(who)
            self._tell()

    def leave(self, who) -> None:
        with self._lock:
            self._active.discard(who)
            self._stuck.discard(who)
            self._tell()

    def stuck(self, who, flag: bool) -> None:
        with self._lock:
            if flag == (who in self._stuck):
                return
            (self._stuck.add if flag else self._stuck.discard)(who)
            self._tell()


class _Download:
    """One file: resolve its address, share its missing pieces among the connections, keep the list."""

    def __init__(self, f: downloads_plan.File, fd: int, side: Path, done: list, *, connections: int, on_bytes, cancel,
                 crew: _Crew, resolver, conn_factory):
        self.f, self.fd, self.side = f, fd, side
        self.done = list(done)
        self.inflight: dict = {}                # worker: (piece start, bytes written up to) for pieces on the way
        self.connections = connections
        self.on_bytes, self.cancel, self.crew = on_bytes, cancel, crew
        self.resolver, self.conn_factory = resolver, conn_factory
        self.lock = threading.Lock()
        self.save_lock = threading.Lock()
        self.refresh_lock = threading.Lock()
        self.stop = threading.Event()
        self.queue: list[tuple[int, int]] = []
        self.error: BaseException | None = None
        self.no_range = False
        self.arrived = 0                  # bytes that came in, over all connections
        self.source: Source | None = None
        self.version = 0
        self.saved_at = time.monotonic()

    # -- bookkeeping
    def _save(self) -> None:
        """Write down what is written, half-done pieces included. The ranges are taken first and the data
        reaches the disk before the list does, so the list never runs ahead of the data."""
        with self.save_lock:
            with self.lock:
                ranges = downloads_plan.merge(self.done + [r for r in self.inflight.values() if r[1] > r[0]])
                self.saved_at = time.monotonic()
            try:
                os.fsync(self.fd)
                downloads_plan._write_list(self.side, self.f, ranges)
            except OSError as e:
                raise downloads_plan._disk_error(self.f, e) from None

    def _due(self) -> bool:
        return time.monotonic() - self.saved_at >= downloads_plan.SAVE_EVERY_S

    def _moved(self, who, a: int, pos: int) -> None:
        """A piece got further: note it, and write the list down when it is due."""
        with self.lock:
            self.inflight[who] = (a, pos)
        if self._due():
            self._save()

    def _settle(self, who, a: int, pos: int) -> None:
        """A piece ends, finished or not: its bytes from the start join the list for good."""
        with self.lock:
            self.inflight.pop(who, None)
            if pos > a:
                self.done = downloads_plan.merge(self.done + [(a, pos)])
        if self._due():
            self._save()

    def _write(self, data: bytes, at: int) -> None:
        view = memoryview(data)
        try:
            while view:
                n = os.pwrite(self.fd, view, at)
                view, at = view[n:], at + n
        except OSError as e:
            raise downloads_plan._disk_error(self.f, e) from None

    def _halt(self) -> bool:
        return self.stop.is_set() or self.cancel.is_set()

    def _pause(self, seconds: float) -> None:
        self.cancel.wait(seconds)

    def _fail(self, e: BaseException) -> None:
        with self.lock:
            if self.error is None:
                self.error = e
        self.stop.set()

    # -- the address
    def _resolve(self, who) -> Source:
        delay = downloads_plan.RETRY_FIRST
        expired = 0
        while True:
            if self._halt():
                raise downloads_plan._Halted()
            try:
                src = self.resolver(self.f.url)
                self.crew.stuck(who, False)
                return src
            except urllib.error.HTTPError as e:
                problem = _http_problem(e.code, self.f.name)
                if isinstance(problem, _Expired) and expired < downloads_plan.MAX_REFRESH:
                    # The signed address the redirect gave ran out before its first byte (another connection
                    # renewed it meanwhile): ask for a new one at once.
                    expired += 1
                    continue
                if not isinstance(problem, _Transient):
                    raise downloads_plan.DownloadError(f"The server refused the download of {self.f.name} (HTTP {e.code}). "
                                        "Try again later.") from None
            except downloads_plan.DownloadError:
                raise
            except NET_ERRORS:
                pass
            self.crew.stuck(who, True)
            self._pause(delay)
            delay = min(delay * 2, downloads_plan.RETRY_MAX)

    def _refresh(self, who, seen: int) -> None:
        with self.refresh_lock:
            if self.version == seen:            # nobody else got a new address meanwhile
                self.source = self._resolve(who)
                self.version += 1

    # -- the pieces
    def _take(self) -> tuple[int, int] | None:
        with self.lock:
            return self.queue.pop(0) if self.queue and not self._halt() else None

    def _stream(self, conn: Conn, who, url: str, a: int, at: list, end: int) -> None:
        """Ask for bytes at[0]..end-1 of the piece that starts at a and write what arrives, moving at[0] along
        (also when it fails part way)."""
        resp = conn.get(url, at[0], end - 1)
        clean = False
        try:
            if resp.status == 200:
                raise _NoRange()
            if resp.status != 206:
                raise _http_problem(resp.status, self.f.name)
            if not (resp.getheader("Content-Range") or "").startswith(f"bytes {at[0]}-"):
                raise _NoRange()
            read = getattr(resp, "read1", resp.read)    # read1: what has arrived, so progress moves as it comes
            while at[0] < end and not self._halt():
                chunk = read(min(downloads_plan.CHUNK, end - at[0]))
                if not chunk:
                    break
                self.crew.stuck(who, False)
                self._write(chunk, at[0])
                at[0] += len(chunk)
                self.arrived += len(chunk)
                self.on_bytes(len(chunk))
                self._moved(who, a, at[0])
            clean = at[0] >= end
        finally:
            if not clean:
                conn.close()                    # a half-read answer cannot share the connection again

    def _piece(self, conn: Conn, who, a: int, b: int) -> int:
        """Fetch one piece, trying again through drops (from the byte where it stopped) for as long as it
        takes. Returns how far it got: b when finished; less when stopped, and the bytes it got are kept."""
        at, delay, refused, arrived = [a], downloads_plan.RETRY_FIRST, 0, self.arrived
        try:
            while True:
                if self._halt():
                    return at[0]
                seen, url, before = self.version, self.source.url, at[0]
                try:
                    self._stream(conn, who, url, a, at, b)
                    if at[0] >= b:
                        return b
                    if self._halt():
                        continue
                    raise _Transient("the connection closed early")
                except _Expired as e:
                    # refused for real only when no connection gets anything: one can be unlucky with each new address
                    refused, arrived = (0 if self.arrived > arrived else refused + 1), self.arrived
                    if refused > downloads_plan.MAX_REFRESH:
                        self._fail(downloads_plan.DownloadError(f"The server refused the download of {self.f.name} "
                                                 f"(HTTP {e.code}). Try again later."))
                        return at[0]
                    try:
                        self._refresh(who, seen)
                    except downloads_plan._Halted:
                        continue
                    except downloads_plan.DownloadError as err:
                        self._fail(err)
                        return at[0]
                except _NoRange:
                    self.no_range = True
                    self.stop.set()
                    return at[0]
                except downloads_plan.DownloadError as err:
                    self._fail(err)
                    return at[0]
                except (_Transient, *NET_ERRORS):
                    conn.close()
                    if conn.reused and at[0] == before:
                        conn.reused = False     # the server closed an idle keep-alive connection: reconnect at once
                        continue
                    if at[0] > before:
                        delay = downloads_plan.RETRY_FIRST     # it was moving: the next drop waits from the start again
                    self.crew.stuck(who, True)
                    self._pause(delay)
                    delay = min(delay * 2, downloads_plan.RETRY_MAX)
        finally:
            self._settle(who, a, at[0])

    def _worker(self, who) -> None:
        conn = self.conn_factory()
        self.crew.join(who)
        try:
            while (p := self._take()) is not None:
                got = self._piece(conn, who, *p)
                if got < p[1]:
                    with self.lock:
                        self.queue.insert(0, (got, p[1]))
                    break
        except BaseException as e:              # a bug must not leave the others waiting forever
            self._fail(e)
        finally:
            conn.close()
            self.crew.leave(who)

    def _sequential(self) -> None:
        """The server ignores ranges: one stream from the start, and from the start again after a drop."""
        with self.lock:
            had, self.done = downloads_plan.covered(self.done), []
        self._save()
        self.on_bytes(-had)
        conn, who, delay, refused = self.conn_factory(), "stream", downloads_plan.RETRY_FIRST, 0
        self.crew.join(who)
        try:
            while True:
                pos = 0
                try:
                    resp = conn.get(self.source.url)
                    if resp.status != 200:
                        raise _http_problem(resp.status, self.f.name)
                    read = getattr(resp, "read1", resp.read)
                    while not self.cancel.is_set():
                        chunk = read(downloads_plan.CHUNK)
                        if not chunk:
                            break
                        self.crew.stuck(who, False)
                        refused = 0
                        if pos + len(chunk) > self.f.size:
                            raise downloads_plan.DownloadError(f"{self.f.name} came out larger than expected, so it was "
                                                "thrown away. Try again.")
                        self._write(chunk, pos)
                        pos += len(chunk)
                        self.on_bytes(len(chunk))
                        with self.lock:
                            self.done = [(0, pos)]
                        if self._due() or pos == self.f.size:
                            self._save()
                    if self.cancel.is_set():
                        self._save()
                        return
                    if pos == self.f.size:
                        return
                    raise _Transient("the connection closed early")
                except _Expired as e:
                    conn.close()
                    self.on_bytes(-pos)
                    refused += 1
                    if refused > downloads_plan.MAX_REFRESH:
                        raise downloads_plan.DownloadError(f"The server refused the download of {self.f.name} (HTTP {e.code}). "
                                            "Try again later.") from None
                    self.source = self._resolve(who)
                    continue
                except (_Transient, *NET_ERRORS):
                    conn.close()
                    self.on_bytes(-pos)
                    with self.lock:                 # this stream starts from the start again
                        self.done = []
                    self._save()
                    self.crew.stuck(who, True)
                    self._pause(delay)
                    delay = min(delay * 2, downloads_plan.RETRY_MAX)
                    if self.cancel.is_set():
                        return
        finally:
            conn.close()
            self.crew.leave(who)

    def run(self) -> None:
        self.crew.join("resolve")
        try:
            self.source = self._resolve("resolve")
        finally:
            self.crew.leave("resolve")
        if self.source.size is not None and self.source.size != self.f.size:
            raise downloads_plan.DownloadError(f"{self.f.name} on the server is not the size Nova expects, so it was not "
                                "downloaded. Try again later.")
        if self.source.ranges:
            self.queue = downloads_plan.pieces(downloads_plan.missing(self.done, self.f.size), downloads_plan.PIECE)
            n = 1 if self.f.size < downloads_plan.SMALL_FILE else max(1, min(downloads_plan.MAX_CONNECTIONS, int(self.connections)))
            threads = [threading.Thread(target=self._worker, args=(i,), name=f"nova-download-{i}", daemon=True)
                       for i in range(min(n, len(self.queue)))]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self._save()
            if self.error is not None:
                raise self.error
            if self.no_range and not self.cancel.is_set():
                self._sequential()
        else:
            self._sequential()
        if self.cancel.is_set():
            raise downloads_plan.DownloadError(downloads_plan.PAUSED)
