"""Setup's downloads, the models that run on this Mac: size, disk check, progress, resume, checksum.

What can be downloaded (every file pinned to one revision and one SHA-256):
  speech     the speech recognizer Nova runs on this Mac (speech_engines.MODELS): Fluid Speech Pro by
             default (25 European languages, about 810 MB); Parakeet v2 (English) or v3, about 2.5 GB
  voice      Pocket TTS, Nova's voice on this Mac (novakit/voice/speak/pocket.py FILES), 141 MB
  decider    d1-2B, the decision model (novakit/brain/decide/d1.py FILES), 1.4 GB
  voiceid    the voice ID model (CAM++, voiceid.MODEL_URL), 30 MB

Speed: a file is fetched in pieces of PIECE bytes over several connections at once (the setting
downloads.connections, 8 by default, 1 to 16), as aria2 does; one connection to Hugging Face gives about
4 MB/s on this Mac. The Hugging Face address is resolved once per file to the signed CDN address it redirects
to, and every piece asks that address for its byte range over the worker's own keep-alive connection. A
signed address that ran out (401, 403, 410) is resolved again. Files under SMALL_FILE use one connection,
and a server that ignores byte ranges gets one plain stream from the start.

Resume: each file is written to "<name>.part" (made full size up front; each piece lands at its own offset)
and "<name>.part.json" lists the byte ranges already written, half-done pieces included (each piece's bytes
from its start). The list is written every SAVE_EVERY_S seconds while bytes arrive and when the download
stops, always after the data reached the disk, so a stop, a sleep, a crash or a drop loses at most the last
couple of seconds per connection. The next try asks only for what is missing, from the exact byte where each
piece stopped. A .part with no list is the older front-to-back kind: its whole pieces from the start count
as done. A file gets its real name only after its SHA-256 matched, so a stopped or tampered download
never looks installed; a mismatch throws the .part and its list away.

Network drops never end a download: a refused or reset connection, a failed name lookup, a timeout, a busy
server (429, 5xx) are tried again after 1, 2, 4 ... up to 30 seconds, for as long as it takes, and the
state shows "waiting" meanwhile. After the Mac wakes from sleep the dead connections time out and the
download carries on by itself. Other problems (404, a wrong checksum, a full disk) stop with a plain sentence.
"""
from __future__ import annotations

import collections
import errno
import hashlib
import http.client
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from novakit.brain.decide import d1, local
from novakit.voice.listen import engines as se
from novakit.voice.listen import voiceid
from novakit.voice.speak import pocket

CHUNK = 1 << 20
PIECE = 16 << 20                  # bytes per range request
SMALL_FILE = 32 << 20             # files under this use one connection
DEFAULT_CONNECTIONS, MAX_CONNECTIONS = 8, 16
TIMEOUT_S = 20                    # a connection silent this long counts as dropped (also after the Mac sleeps)
RETRY_FIRST, RETRY_MAX = 1.0, 30.0
MAX_REFRESH = 3                   # new signed addresses in a row that are still refused: the refusal is real
SAVE_EVERY_S = 2.0                # the list is written down at least this often while bytes arrive
SPEED_WINDOW_S = 3.0
UA = "curl/8.4.0"
WAITING = "Waiting for the internet. The download carries on by itself."
PAUSED = "Download paused. It will carry on where it stopped."
VOICEID_BYTES = 29596979
DISK_MARGIN = 1.10          # keep 10% more free than the download needs


class DownloadError(RuntimeError):
    """A plain sentence for the user."""


@dataclass(frozen=True)
class File:
    name: str
    url: str
    size: int
    sha256: str


@dataclass
class Item:
    id: str
    name: str
    purpose: str
    dest: Path
    files: list = field(default_factory=list)
    also_ok: Callable[[], bool] | None = None    # installed elsewhere (the Hugging Face cache)
    model: str = ""                              # the model's own name, for setup ("Parakeet v2")
    kind: str = ""                               # what it does, plain words ("speech recognition")

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    def installed(self) -> bool:
        if self.also_ok is not None:
            try:
                if self.also_ok():
                    return True
            except Exception:
                pass
        return all((self.dest / f.name).is_file() and (self.dest / f.name).stat().st_size == f.size
                   for f in self.files)

    def have_bytes(self) -> int:
        """Bytes already here: finished files plus the complete pieces of partial downloads."""
        n = 0
        for f in self.files:
            p = self.dest / f.name
            if p.is_file() and p.stat().st_size == f.size:
                n += f.size
            else:
                n += covered(done_ranges(f, self.dest))
        return n

    def view(self) -> dict:
        inst = self.installed()
        have = self.size if inst else self.have_bytes()
        return {"id": self.id, "name": self.name, "model": self.model or self.name, "kind": self.kind,
                "purpose": self.purpose, "bytes": self.size,
                "size": human(self.size), "installed": inst, "have": have, "resumable": 0 < have < self.size}


def human(n: int) -> str:
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return (f"{n:.0f} {unit}" if unit in ("bytes", "KB", "MB") else f"{n:.1f} {unit}")
        n /= 1000
    return f"{n:.1f} TB"


# ------------------------------------------------------------------------------------------ catalog
def speech_item(spec: str = "fluid-pro") -> Item:
    m = se.MODELS[spec]
    files = [File(name, f"https://huggingface.co/{m.repo}/resolve/{m.revision}/{remote}", size, sha)
             for name, (remote, size, sha) in m.files.items()]
    model = "Fluid Speech Pro" if spec == "fluid-pro" else "Parakeet " + spec.rsplit("-", 1)[-1]
    return Item(f"speech:{spec}", f"Speech recognizer ({model})",
                "Turns your voice into text on this Mac. " + m.note, se.model_dir(spec), files,
                also_ok=lambda: se.installed(spec), model=model, kind="speech recognition")


def voice_item(dest: Path | None = None) -> Item:
    files = [File(n, f"https://huggingface.co/{repo}/resolve/{rev}/{there}", size, sha)
             for n, (repo, rev, there, size, sha) in pocket.FILES.items()]
    return Item("voice:pocket-tts", "Nova's voice (Pocket TTS)", "Speaks Nova's replies on this Mac, no internet needed.",
                Path(dest or pocket.DIR), files, model="Pocket TTS", kind="voice")


def voiceid_item(dest: Path | None = None) -> Item:
    return Item("voiceid", "Voice ID model", "Lets Nova answer only to your voice. Runs on this Mac.",
                Path(dest or (voiceid.DEFAULT_DIR / "models")),
                [File(voiceid.MODEL_NAME, voiceid.MODEL_URL, VOICEID_BYTES, voiceid.MODEL_SHA256)],
                model="Voice ID", kind="knows it is you")


def speech_spec(language: str = "en") -> str:
    """The speech model a new install downloads: fluid-pro for English and its other 24 languages (and for any
    language: it is the same family as parakeet-v3, smaller and more accurate)."""
    return "fluid-pro"


def decider_item(dest: Path | None = None) -> Item:
    files = [File(n, f"https://huggingface.co/{d1.REPO}/resolve/{d1.REVISION}/{n}", size, sha)
             for n, (size, sha) in d1.FILES.items()]
    return Item("decider:d1", "Decision model (d1-2B)", "Decides on this Mac, in a blink, what your words mean and does small steps.",
                Path(dest or d1.DIR), files, also_ok=None if dest else _d1_elsewhere, model="d1-2B", kind="quick decisions")


def _d1_elsewhere() -> bool:
    try:
        return bool(local.local_model_path(d1.REPO))
    except FileNotFoundError:
        return False


def plan(language: str = "en") -> list[Item]:
    """What runs on this Mac: speech recognition, the voice, the decision model and voice ID."""
    return [speech_item(speech_spec(language)), voice_item(), decider_item(), voiceid_item()]


def disk_free(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def disk_check(items: list[Item], free: Callable[[Path], int] = disk_free) -> dict:
    """Bytes still to fetch, bytes free, and whether that fits with a 10% margin."""
    need = sum(max(0, it.size - it.have_bytes()) for it in items if not it.installed())
    avail = free(items[0].dest) if items else 0
    ok = need == 0 or avail >= need * DISK_MARGIN
    msg = "" if ok else (f"Nova needs {human(int(need * DISK_MARGIN))} free and this Mac has {human(avail)}. "
                         "Free some space (Settings > General > Storage), then try again.")
    return {"need": need, "need_text": human(need), "free": avail, "free_text": human(avail), "ok": ok, "message": msg}


# ------------------------------------------------------------------------------------------ resume list
def merge(ranges) -> list[tuple[int, int]]:
    """Byte ranges [start, end) sorted, with touching and overlapping ones joined."""
    out: list[list[int]] = []
    for a, b in sorted((int(a), int(b)) for a, b in ranges if b > a):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def covered(ranges) -> int:
    return sum(b - a for a, b in ranges)


def missing(done, size: int) -> list[tuple[int, int]]:
    gaps, at = [], 0
    for a, b in merge(done):
        if a > at:
            gaps.append((at, a))
        at = max(at, b)
    if at < size:
        gaps.append((at, size))
    return gaps


def pieces(gaps, piece: int) -> list[tuple[int, int]]:
    return [(a, min(a + piece, b)) for g0, b in gaps for a in range(g0, b, piece)]


def _paths(f: File, dest: Path) -> tuple[Path, Path, Path]:
    return dest / f.name, dest / (f.name + ".part"), dest / (f.name + ".part.json")


def _read_list(side: Path, f: File) -> list | None:
    """The complete ranges from "<name>.part.json", or None when it is unreadable or for another file."""
    try:
        d = json.loads(side.read_text())
        if d.get("size") != f.size or d.get("sha256") != f.sha256:
            return None
        return merge((a, b) for a, b in d.get("done", []) if 0 <= int(a) < int(b) <= f.size)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def done_ranges(f: File, dest: Path) -> list[tuple[int, int]]:
    """What of f its .part already holds: the list's ranges, or for a .part from before the list (written
    front to back) its whole pieces from the start."""
    _, part, side = _paths(f, dest)
    if not part.is_file():
        return []
    if side.is_file():
        return _read_list(side, f) or []
    n = part.stat().st_size
    if n > f.size:
        return []
    k = n if n == f.size else (n // PIECE) * PIECE
    return [(0, k)] if k else []


def _write_list(side: Path, f: File, done) -> None:
    tmp = side.with_name(side.name + ".tmp")
    tmp.write_text(json.dumps({"size": f.size, "sha256": f.sha256, "piece": PIECE,
                               "done": [list(r) for r in merge(done)]}))
    os.replace(tmp, side)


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
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-0",
                                               "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=timeout or TIMEOUT_S) as r:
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
        self.timeout = timeout or TIMEOUT_S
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
            raise DownloadError(f"Nova cannot download from {u.scheme or 'that'} addresses.")
        self._c, self._key = c, key
        return c

    def get(self, url: str, start: int = 0, end: int | None = None) -> http.client.HTTPResponse:
        """GET bytes start..end (inclusive), or the whole file when end is None."""
        u = urllib.parse.urlsplit(url)
        c = self._open(u)
        self.reused = c.sock is not None
        headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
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
    return DownloadError(f"The server refused the download of {name} (HTTP {code}). Try again later.")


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

    def __init__(self, f: File, fd: int, side: Path, done: list, *, connections: int, on_bytes, cancel,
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
                ranges = merge(self.done + [r for r in self.inflight.values() if r[1] > r[0]])
                self.saved_at = time.monotonic()
            try:
                os.fsync(self.fd)
                _write_list(self.side, self.f, ranges)
            except OSError as e:
                raise _disk_error(self.f, e) from None

    def _due(self) -> bool:
        return time.monotonic() - self.saved_at >= SAVE_EVERY_S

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
                self.done = merge(self.done + [(a, pos)])
        if self._due():
            self._save()

    def _write(self, data: bytes, at: int) -> None:
        view = memoryview(data)
        try:
            while view:
                n = os.pwrite(self.fd, view, at)
                view, at = view[n:], at + n
        except OSError as e:
            raise _disk_error(self.f, e) from None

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
        delay = RETRY_FIRST
        expired = 0
        while True:
            if self._halt():
                raise _Halted()
            try:
                src = self.resolver(self.f.url)
                self.crew.stuck(who, False)
                return src
            except urllib.error.HTTPError as e:
                problem = _http_problem(e.code, self.f.name)
                if isinstance(problem, _Expired) and expired < MAX_REFRESH:
                    # The signed address the redirect gave ran out before its first byte (another connection
                    # renewed it meanwhile): ask for a new one at once.
                    expired += 1
                    continue
                if not isinstance(problem, _Transient):
                    raise DownloadError(f"The server refused the download of {self.f.name} (HTTP {e.code}). "
                                        "Try again later.") from None
            except DownloadError:
                raise
            except NET_ERRORS:
                pass
            self.crew.stuck(who, True)
            self._pause(delay)
            delay = min(delay * 2, RETRY_MAX)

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
                chunk = read(min(CHUNK, end - at[0]))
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
        at, delay, refused, arrived = [a], RETRY_FIRST, 0, self.arrived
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
                    if refused > MAX_REFRESH:
                        self._fail(DownloadError(f"The server refused the download of {self.f.name} "
                                                 f"(HTTP {e.code}). Try again later."))
                        return at[0]
                    try:
                        self._refresh(who, seen)
                    except _Halted:
                        continue
                    except DownloadError as err:
                        self._fail(err)
                        return at[0]
                except _NoRange:
                    self.no_range = True
                    self.stop.set()
                    return at[0]
                except DownloadError as err:
                    self._fail(err)
                    return at[0]
                except (_Transient, *NET_ERRORS):
                    conn.close()
                    if conn.reused and at[0] == before:
                        conn.reused = False     # the server closed an idle keep-alive connection: reconnect at once
                        continue
                    if at[0] > before:
                        delay = RETRY_FIRST     # it was moving: the next drop waits from the start again
                    self.crew.stuck(who, True)
                    self._pause(delay)
                    delay = min(delay * 2, RETRY_MAX)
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
            had, self.done = covered(self.done), []
        self._save()
        self.on_bytes(-had)
        conn, who, delay, refused = self.conn_factory(), "stream", RETRY_FIRST, 0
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
                        chunk = read(CHUNK)
                        if not chunk:
                            break
                        self.crew.stuck(who, False)
                        refused = 0
                        if pos + len(chunk) > self.f.size:
                            raise DownloadError(f"{self.f.name} came out larger than expected, so it was "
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
                    if refused > MAX_REFRESH:
                        raise DownloadError(f"The server refused the download of {self.f.name} (HTTP {e.code}). "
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
                    delay = min(delay * 2, RETRY_MAX)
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
            raise DownloadError(f"{self.f.name} on the server is not the size Nova expects, so it was not "
                                "downloaded. Try again later.")
        if self.source.ranges:
            self.queue = pieces(missing(self.done, self.f.size), PIECE)
            n = 1 if self.f.size < SMALL_FILE else max(1, min(MAX_CONNECTIONS, int(self.connections)))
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
            raise DownloadError(PAUSED)


class _Halted(Exception):
    """Cancel or another worker's failure stopped a wait."""


def _disk_error(f: File, e: OSError) -> DownloadError:
    if e.errno in (errno.ENOSPC, errno.EDQUOT):
        return DownloadError(f"This Mac ran out of space while downloading {f.name}. Free some space "
                             "(Settings > General > Storage), then try again; it will carry on.")
    return DownloadError(f"Nova could not write {f.name} ({e.strerror or type(e).__name__}).")


def sha256_file(path: Path, on_bytes: Callable[[int], None] = lambda n: None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            on_bytes(len(chunk))
    return h.hexdigest()


def fetch_file(f: File, dest: Path, *, connections: int = DEFAULT_CONNECTIONS,
               on_bytes: Callable[[int], None] = lambda n: None, cancel: threading.Event | None = None,
               on_verify: Callable[[int], None] = lambda n: None, on_wait: Callable[[bool], None] = lambda w: None,
               resolver: Callable[[str], Source] = resolve, conn_factory: Callable[[], Conn] = Conn) -> Path:
    """Download one file into dest, carrying on from what is there, then check its SHA-256. Returns the
    final path. on_bytes gets the new bytes (negative when a stopped piece is given back); on_wait(True)
    while no connection gets through."""
    dest.mkdir(parents=True, exist_ok=True)
    final, part, side = _paths(f, dest)
    if final.is_file() and final.stat().st_size == f.size:
        return final
    cancel = cancel if cancel is not None else threading.Event()
    if cancel.is_set():
        raise DownloadError(PAUSED)
    done = done_ranges(f, dest)
    if part.is_file() and not done and (side.is_file() or part.stat().st_size > f.size):
        part.unlink()                   # a list for another file, or a part larger than the file: start again
    try:
        _write_list(side, f, done)      # the list first: a .part without one is the older front-to-back kind
        fd = os.open(part, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as e:
        raise _disk_error(f, e) from None
    try:
        try:
            if os.fstat(fd).st_size != f.size:
                os.ftruncate(fd, f.size)
        except OSError as e:
            raise _disk_error(f, e) from None
        if covered(done) < f.size:
            crew = _Crew(on_wait)
            try:
                _Download(f, fd, side, done, connections=connections, on_bytes=on_bytes, cancel=cancel,
                          crew=crew, resolver=resolver, conn_factory=conn_factory).run()
            except _Halted:
                raise DownloadError(PAUSED) from None
    finally:
        os.close(fd)
    if sha256_file(part, on_verify) != f.sha256:
        part.unlink(missing_ok=True)
        side.unlink(missing_ok=True)
        raise DownloadError(f"{f.name} did not match its checksum, so it was thrown away. Download it again.")
    part.replace(final)
    side.unlink(missing_ok=True)
    return final


# ------------------------------------------------------------------------------------------ the job
class Job:
    """Downloads a list of items on a background thread. progress() is a snapshot for the window.
    state: idle, running, waiting (no connection gets through; it carries on by itself), paused, error, done."""

    def __init__(self, items: list[Item], *, connections: int | None = None, clock=time.monotonic,
                 resolver: Callable[[str], Source] = resolve, conn_factory: Callable[[], Conn] = Conn):
        self.items = items
        self.connections = int(connections or DEFAULT_CONNECTIONS)
        self.resolver, self.conn_factory = resolver, conn_factory
        self.clock = clock
        self.cancel = threading.Event()
        self._lock = threading.Lock()
        self.total = sum(it.size for it in items)
        self.done = sum(it.size if it.installed() else it.have_bytes() for it in items)
        self.verified = 0
        self.state = "idle"
        self.current = ""
        self.message = ""
        self._samples: collections.deque = collections.deque([(clock(), self.done)])
        self.thread: threading.Thread | None = None

    def _add(self, n: int) -> None:
        with self._lock:
            self.done += n
            now = self.clock()
            if now - self._samples[-1][0] >= 0.1:
                self._samples.append((now, self.done))

    def _waiting(self, flag: bool) -> None:
        with self._lock:
            if self.state in ("running", "waiting"):
                self.state, self.message = ("waiting", WAITING) if flag else ("running", "")

    def run(self) -> None:
        with self._lock:
            self.state, self.message = "running", ""
            self._samples = collections.deque([(self.clock(), self.done)])
        try:
            for it in self.items:
                if it.installed():
                    continue
                self.current = it.name
                for f in it.files:
                    fetch_file(f, it.dest, connections=self.connections, on_bytes=self._add, cancel=self.cancel,
                               on_verify=lambda n: setattr(self, "verified", self.verified + n),
                               on_wait=self._waiting, resolver=self.resolver, conn_factory=self.conn_factory)
            with self._lock:
                self.state, self.current, self.message = "done", "", "Everything is downloaded and checked."
        except Exception as e:
            msg = str(e) if isinstance(e, DownloadError) else (
                f"The download stopped ({type(e).__name__}). Try again; it will carry on where it stopped.")
            with self._lock:
                self.state = "paused" if self.cancel.is_set() else "error"
                self.message = msg

    def start(self) -> "Job":
        if self.thread and self.thread.is_alive():
            return self
        self.cancel.clear()
        self.thread = threading.Thread(target=self.run, name="nova-downloads", daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.cancel.set()

    def speed(self) -> float:
        """Bytes a second over the last SPEED_WINDOW_S seconds (0 when nothing moved in that time)."""
        now = self.clock()
        with self._lock:
            done, s = self.done, self._samples
            while len(s) > 1 and s[1][0] <= now - SPEED_WINDOW_S:
                s.popleft()
            t0, d0 = s[0]
        el = now - t0
        return max(0.0, (done - d0) / el) if el >= 0.5 else 0.0

    def progress(self) -> dict:
        with self._lock:
            done, state = self.done, self.state
        speed = self.speed() if state == "running" else 0.0
        left = max(0, self.total - done)
        return {"state": state, "current": self.current, "message": self.message,
                "done": done, "total": self.total, "fraction": (done / self.total) if self.total else 1.0,
                "done_text": human(done), "total_text": human(self.total),
                "speed_text": (human(int(speed)) + "/s") if speed else "",
                "eta_s": int(left / speed) if speed > 0 else None,
                "items": [it.view() for it in self.items]}


class SampleJob(Job):
    """Sample mode: progress moves on its own and nothing is written."""

    def __init__(self, items: list[Item], seconds: float = 8.0, clock=time.monotonic):
        super().__init__(items, clock=clock)
        self.done = 0
        self._samples = collections.deque([(clock(), 0)])
        self.seconds = seconds

    def run(self) -> None:
        self.state = "running"
        self._samples = collections.deque([(self.clock(), self.done)])
        step = self.total / max(1, int(self.seconds * 10))
        while self.done < self.total and not self.cancel.is_set():
            time.sleep(0.1)
            self._add(int(min(step, self.total - self.done)))
            self.current = next((it.name for it in self.items if True), "")
        self.state = "paused" if self.cancel.is_set() else "done"
        self.message = PAUSED if self.cancel.is_set() else "Everything is downloaded and checked."

    def progress(self) -> dict:
        """As on a new Mac: items fill in order with the pretend bytes, whatever this Mac has installed."""
        p = super().progress()
        left, views = p["done"], []
        for it in self.items:
            got = max(0, min(it.size, left))
            left -= got
            views.append(dict(it.view(), installed=got >= it.size, have=got, resumable=False))
            if 0 < got < it.size or (got == 0 and not p["current"]):
                p["current"] = p["current"] or it.name
        p["items"] = views
        cur = next((v for v in views if not v["installed"]), None)
        if cur and p["state"] == "running":
            p["current"] = cur["name"]
        return p
