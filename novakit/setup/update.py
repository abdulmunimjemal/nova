"""Nova's updates: from its git repository, or signed ones with a way back (those ported from Freefall).

A copy that was cloned with git updates from there (from_git below): it pulls, and install.sh builds what changed. A copy from
the disk image has no repository, and is told where the newest installer is; opened, that replaces the Nova folder and keeps
the data. The rest of this file is the signed way. It is used only by a copy that has a publisher's key in update_keys.json;
Nova's own releases do not use it today.

Nothing here runs on its own. The menu bar, the Nova window or
`.venv/bin/python -m novakit.setup.update ...` calls it only after the user asked, or after they
turned on the daily check (settings `updates.check_daily`, off by default).

Where updates come from: a "feed", set by settings `updates.source`. It is a folder
on this Mac, a file:// URL or an https:// URL. Empty means DATA/updates/feed, where
DATA is ~/Library/Application Support/Nova (NOVA_DATA_DIR overrides it). No hosting
account is needed. A feed holds three files:

    nova-update.json       the manifest: version, archive, size, sha256, notes, min version
    nova-update.json.sig   Ed25519 signature of the manifest's exact bytes (base64)
    nova-<version>.tar.gz  the Nova source tree (no .venv, caches or bench results)

What makes an update trusted (Freefall's rules, kept):
1. The manifest is signed with Ed25519 by the publisher's key, which is kept outside
   the repo, and it verifies against a public key shipped in this copy
   (update_keys.json next to this file). No key in this copy: no verified updates.
2. Its version is strictly newer than the running one (never a downgrade), and
   this copy is at least the manifest's min_version.
3. The archive's size is a hard cap while streaming, and its SHA-256 must match the
   manifest before it is used.
4. A remote feed is https only, every redirect too, with no user name or password.
5. The archive holds only plain files and folders with safe relative paths (no
   absolute paths, no "..", no links of any kind, nothing inside .venv or caches),
   and its VERSION file names the manifest's version.

Install backs up every file it will replace into DATA/updates/backups/<old version>/
and writes the new files over the source tree, each one atomically. If writing fails
half way, the backup is put back at once. Rollback restores that backup. Neither
restarts Nova: both say a restart is needed, and the main session restarts Nova
after asking the user.

Ed25519 is implemented here in pure Python (RFC 8032, section 6), so no package is
needed in .venv. Verifying is what matters for safety; signing is used only by the
publisher's own `sign` command on their own Mac.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import fcntl
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import quote, unquote, urljoin, urlsplit
from novakit.safety.secret_scan import secrets_in
from novakit.core import paths

# ----------------------------------------------------------------------- constants
ROOT = paths.ROOT  # the Nova source tree this copy runs from
KEYS_FILE = paths.ROOT / "update_keys.json"
VERSION_FILE = "VERSION"
MANIFEST_NAME = "nova-update.json"
SIGNATURE_NAME = MANIFEST_NAME + ".sig"
SIGNING_KEY = paths.CONFIG_DIR / "update-signing" / "nova-update.key"
KEY_KIND = "nova-update-ed25519-signing-key"
USER_AGENT = "Nova-update-check"

# Freefall's numbers.
TIMEOUT = 10.0  # seconds per connect and per read
MAX_MANIFEST_BYTES = 64 * 1024
MAX_SIGNATURE_BYTES = 4 * 1024
MAX_ASSET_BYTES = 2 * 1024 * 1024 * 1024  # a manifest asking for more is refused
MAX_REDIRECTS = 5
DAILY_SECONDS = 24 * 3600
FAILURES_BEFORE_ROLLBACK = 2
# Nova's own: the source tree is small, so these are generous.
MAX_MEMBERS = 50_000
MAX_UNPACKED_BYTES = MAX_ASSET_BYTES
MAX_NOTES = 4000

SEMVER = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")
ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
TOP_KEYS = {"schema", "app", "version", "min_version", "archive", "size", "sha256", "notes", "published"}

# What a release leaves out, and what an update may never write into.
EXCLUDE_DIRS = frozenset({
    ".venv", "venv", "__pycache__", ".pytest_cache", ".scratch", ".git", ".mypy_cache",
    ".ruff_cache", "node_modules", ".idea", ".vscode", ".claude",   # .claude: agent settings and worktrees
})
EXCLUDE_PATHS = frozenset({"bench/results", "audio/nova_audio", "dist", "build"})
EXCLUDE_NAMES = frozenset({".DS_Store", ".env"})
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".key", ".pem", ".p12", ".dmg", ".part", ".bak")


class UpdateError(Exception):
    """A refusal or failure, in plain words for the user."""


class NotFound(UpdateError):
    """The feed has no such file."""


# ---------------------------------------------------------------- Ed25519 (RFC 8032)
_P = 2**255 - 19
_Q = 2**252 + 27742317777372353535851937790883648493  # the group order (L in the RFC)
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


def _add(a: tuple, b: tuple) -> tuple:
    """Point addition in extended coordinates (X, Y, Z, T)."""
    A = (a[1] - a[0]) * (b[1] - b[0]) % _P
    B = (a[1] + a[0]) * (b[1] + b[0]) % _P
    C = 2 * a[3] * b[3] * _D % _P
    D = 2 * a[2] * b[2] % _P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _mul(s: int, pt: tuple) -> tuple:
    q = (0, 1, 1, 0)  # the neutral element
    while s > 0:
        if s & 1:
            q = _add(q, pt)
        pt = _add(pt, pt)
        s >>= 1
    return q


def _equal(a: tuple, b: tuple) -> bool:
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None  # not canonical
    x2 = (y * y - 1) * _inv(_D * y * y + 1) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(pt: tuple) -> bytes:
    zi = _inv(pt[2])
    x, y = pt[0] * zi % _P, pt[1] * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decompress(s: bytes) -> tuple | None:
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _h(data: bytes) -> int:
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % _Q


def _expand(seed: bytes) -> tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError("an Ed25519 private key is 32 bytes")
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def ed25519_public(seed: bytes) -> bytes:
    return _compress(_mul(_expand(seed)[0], _G))


def ed25519_sign(seed: bytes, msg: bytes) -> bytes:
    """Not constant time: fine for the publisher signing a release on their own Mac."""
    a, prefix = _expand(seed)
    pub = _compress(_mul(a, _G))
    r = _h(prefix + msg)
    big_r = _compress(_mul(r, _G))
    s = (r + _h(big_r + pub + msg) * a) % _Q
    return big_r + s.to_bytes(32, "little")


def ed25519_verify(public: bytes, msg: bytes, sig: bytes) -> bool:
    if len(public) != 32 or len(sig) != 64:
        return False
    a = _decompress(public)
    r = _decompress(sig[:32])
    if a is None or r is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _Q:
        return False  # malleable or not canonical
    k = _h(sig[:32] + public + msg)
    return _equal(_mul(s, _G), _add(r, _mul(k, a)))


# ------------------------------------------------------------------------ versions
def parse_version(text: str) -> tuple[int, int, int]:
    m = SEMVER.fullmatch((text or "").strip())
    if not m:
        raise UpdateError(f"{text!r} is not a version like 1.2.3.")
    return tuple(int(g) for g in m.groups())  # type: ignore[return-value]


def read_version(root: Path | None = None) -> str:
    """The VERSION file of the source tree; 0.0.0 when it is missing or unreadable."""
    try:
        text = (Path(root or ROOT) / VERSION_FILE).read_text(encoding="utf-8").strip()
        parse_version(text)
        return text
    except (OSError, UnicodeDecodeError, UpdateError):
        return "0.0.0"


# ------------------------------------------------------------------- data and state
def data_dir() -> Path:
    """DATA folder, as novakit/ui/control.py data_dir(). NOVA_DATA_DIR overrides it."""
    path = paths.data_dir()
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path


def updates_dir(data: Path | None = None) -> Path:
    d = (data or data_dir()) / "updates"
    d.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(d, 0o700)
    return d


def _settings(data: Path) -> dict:
    try:
        s = json.loads((data / "settings.json").read_text(encoding="utf-8")).get("updates")
    except (OSError, ValueError, AttributeError):
        return {}
    return s if isinstance(s, dict) else {}


def configured_source(data: Path | None = None) -> str:
    s = _settings(data or data_dir()).get("source", "")
    return s.strip() if isinstance(s, str) else ""


def _state_path(data: Path) -> Path:
    return updates_dir(data) / "state.json"


def load_state(data: Path | None = None) -> dict:
    try:
        s = json.loads(_state_path(data or data_dir()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return s if isinstance(s, dict) else {}


def _save_state(data: Path, **changes) -> dict:
    s = load_state(data)
    s.update(changes)
    _write_json(_state_path(data), s)
    return s


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _lock(data: Path):
    """One install, rollback or record at a time (the menu and the window may both ask)."""
    fh = open(updates_dir(data) / ".lock", "a+")
    try:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise UpdateError("Another update or rollback is running. Try again in a moment.") from None
        yield
    finally:
        fh.close()


# ---------------------------------------------------------------------------- keys
def load_keys(path: Path | None = None) -> list[bytes]:
    """Raw 32-byte Ed25519 public keys. Missing file or empty list: none.

    Format (Freefall's): {"schema": 1, "keys": [{"id": "2026-12", "ed25519": "<base64>"}]}"""
    path = Path(path or KEYS_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise UpdateError("This copy's update key file is damaged, so no update can be verified.") from None
    entries = data.get("keys") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UpdateError("This copy's update key file is damaged, so no update can be verified.")
    keys = []
    for e in entries:
        raw = e.get("ed25519") if isinstance(e, dict) else None
        try:
            key = base64.b64decode(raw or "", validate=True)
        except (binascii.Error, ValueError):
            key = b""
        if len(key) != 32 or _decompress(key) is None:
            raise UpdateError("This copy's update key file has a key that is not an Ed25519 public key.")
        keys.append(key)
    return keys


def verify_signature(manifest: bytes, signature_b64: bytes, keys: list[bytes]) -> None:
    if not keys:
        raise UpdateError("This copy of Nova has no update key, so no update can be verified.")
    try:
        sig = base64.b64decode(b"".join(signature_b64.split()), validate=True)
    except (binascii.Error, ValueError):
        raise UpdateError("The update's signature is not readable, so the update was refused.") from None
    if len(sig) != 64:
        raise UpdateError("The update's signature is not readable, so the update was refused.")
    if any(ed25519_verify(k, manifest, sig) for k in keys):
        return
    raise UpdateError("The update is not signed by Nova's update key, so it was refused.")


# ------------------------------------------------------------------------ manifest
@dataclass
class Manifest:
    version: str
    min_version: str
    archive: str
    size: int
    sha256: str
    notes: str
    published: str


def parse_manifest(raw: bytes) -> Manifest:
    """Schema 1 exactly. Anything else is refused."""
    bad = "The update's manifest is not valid, so the update was refused"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise UpdateError(f"{bad} (not JSON).") from None
    if not isinstance(data, dict) or set(data) != TOP_KEYS:
        raise UpdateError(f"{bad} (unexpected fields).")
    if data["schema"] != 1 or isinstance(data["schema"], bool):
        raise UpdateError(f"{bad} (schema {data['schema']!r}, this copy reads 1).")
    if data["app"] != "nova":
        raise UpdateError(f"{bad} (it is not a Nova update).")
    version, min_version = data["version"], data["min_version"]
    if not isinstance(version, str) or not SEMVER.fullmatch(version):
        raise UpdateError(f"{bad} (version {version!r}).")
    if not isinstance(min_version, str) or (min_version and not SEMVER.fullmatch(min_version)):
        raise UpdateError(f"{bad} (min_version {min_version!r}).")
    if min_version and parse_version(min_version) > parse_version(version):
        raise UpdateError(f"{bad} (min_version is newer than the version).")
    name, digest, size = data["archive"], data["sha256"], data["size"]
    if (not isinstance(name, str) or not ASSET_NAME.fullmatch(name) or ".." in name
            or not name.endswith(".tar.gz") or name in (MANIFEST_NAME, SIGNATURE_NAME)):
        raise UpdateError(f"{bad} (archive name {name!r}).")
    if not isinstance(digest, str) or not SHA256_HEX.fullmatch(digest):
        raise UpdateError(f"{bad} (sha256).")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_ASSET_BYTES:
        raise UpdateError(f"{bad} (size).")
    notes, published = data["notes"], data["published"]
    if not isinstance(notes, str) or len(notes) > MAX_NOTES:
        raise UpdateError(f"{bad} (notes).")
    if not isinstance(published, str) or len(published) > 64:
        raise UpdateError(f"{bad} (published).")
    return Manifest(version, min_version, name, size, digest, notes, published)


# ---------------------------------------------------------------------------- feed
@dataclass(frozen=True)
class Feed:
    kind: str  # "local" or "https"
    location: str  # a folder path, or a base URL without the trailing slash
    default: bool = False

    def describe(self) -> str:
        return self.location


def resolve_feed(source: str | None = None, data: Path | None = None) -> Feed:
    """The feed named by `source` (or the setting). Raises UpdateError for anything refused."""
    data = data or data_dir()
    s = (configured_source(data) if source is None else source).strip()
    if not s:
        return Feed("local", str(updates_dir(data) / "feed"), default=True)
    low = s.lower()
    if low.startswith("https://"):
        parts = urlsplit(s)
        if not parts.hostname or parts.username or parts.password:
            raise UpdateError("The update address must be https://host/folder, with no user name or password.")
        if parts.query or parts.fragment:
            raise UpdateError("The update address must be a plain https:// folder address.")
        base = s.rstrip("/")
        if base.endswith("/" + MANIFEST_NAME):
            base = base[: -len(MANIFEST_NAME) - 1]
        return Feed("https", base)
    if low.startswith("file://"):
        parts = urlsplit(s)
        if parts.netloc not in ("", "localhost"):
            raise UpdateError("A file:// update address must point to a folder on this Mac.")
        s = unquote(parts.path)
    elif "://" in s:
        raise UpdateError("Updates come only from a folder on this Mac or an https:// address.")
    p = Path(s).expanduser()
    if not p.is_absolute():
        raise UpdateError("The update folder must be a full path, like ~/Nova-updates.")
    if p.name == MANIFEST_NAME:
        p = p.parent
    return Feed("local", str(p))


def _tls_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover
        return ssl.create_default_context()


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise UpdateError(f"Refused a download from {parts.scheme or '?'}://{parts.hostname or '?'}: "
                          "remote updates come only over HTTPS.")


def _network_words(exc: BaseException, timeout: float) -> str:
    if isinstance(exc, TimeoutError) or "timed out" in str(exc):
        return f"The update source did not answer within {timeout:g} seconds. Check the connection and try again."
    if isinstance(exc, ssl.SSLError):
        return "The secure connection to the update source failed, so nothing was downloaded."
    return "Could not reach the update source. Check the connection and try again."


def _open(url: str, timeout: float):
    """GET `url` over HTTPS, following redirects only to HTTPS. Returns (conn, response)."""
    for _ in range(MAX_REDIRECTS + 1):
        _check_url(url)
        parts = urlsplit(url)
        conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=timeout, context=_tls_context())
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        try:
            # Exactly two headers of our own: no cookies, no auth, no body, no machine id.
            conn.putrequest("GET", path, skip_accept_encoding=True)
            conn.putheader("Accept", "application/octet-stream")
            conn.putheader("User-Agent", USER_AGENT)
            conn.endheaders()
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            raise UpdateError(_network_words(exc, timeout)) from None
        if resp.status in (301, 302, 303, 307, 308):
            location = resp.getheader("Location")
            conn.close()
            if not location:
                raise UpdateError("The update source sent a redirect without a destination.")
            url = urljoin(url, location)
            continue
        if resp.status != 200:
            conn.close()
            if resp.status == 404:
                raise NotFound("The update or one of its files was not found.")
            if resp.status in (403, 429):
                raise UpdateError("The update source is limiting requests right now. Try again later.")
            raise UpdateError(f"The update source answered {resp.status}. Try again later.")
        return conn, resp
    raise UpdateError("Too many redirects from the update source.")


def _deadline_check(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise UpdateError("The update took too long, so it was stopped. Nothing was changed.")


def _chunks(feed: Feed, name: str, timeout: float, deadline: float | None) -> Iterator[bytes]:
    if feed.kind == "local":
        try:
            fh = open(Path(feed.location) / name, "rb")
        except FileNotFoundError:
            raise NotFound(f"{name} is not in {feed.location}.") from None
        except OSError as exc:
            raise UpdateError(f"Could not read {name} from {feed.location} ({exc.strerror}).") from None
        with fh:
            while chunk := fh.read(1 << 20):
                _deadline_check(deadline)
                yield chunk
        return
    conn, resp = _open(feed.location + "/" + quote(name), timeout)
    try:
        while True:
            _deadline_check(deadline)
            try:
                chunk = resp.read(1 << 20)
            except (OSError, http.client.HTTPException) as exc:
                raise UpdateError(_network_words(exc, timeout)) from None
            if not chunk:
                return
            yield chunk
    finally:
        conn.close()


def fetch(feed: Feed, name: str, cap: int, timeout: float = TIMEOUT, deadline: float | None = None) -> bytes:
    out = bytearray()
    for chunk in _chunks(feed, name, timeout, deadline):
        out += chunk
        if len(out) > cap:
            raise UpdateError(f"{name} was larger than allowed, so it was refused.")
    return bytes(out)


def _find(feed: Feed, current: tuple, keys: list[bytes], timeout: float, deadline: float | None) -> Manifest | None:
    """The verified, strictly newer manifest, or None when there is nothing newer."""
    if feed.kind == "local" and not Path(feed.location).is_dir():
        if feed.default:
            return None  # no feed folder yet: nothing to install
        raise UpdateError(f"The update folder {feed.location} does not exist.")
    try:
        raw = fetch(feed, MANIFEST_NAME, MAX_MANIFEST_BYTES, timeout, deadline)
    except NotFound:
        return None
    try:
        sig = fetch(feed, SIGNATURE_NAME, MAX_SIGNATURE_BYTES, timeout, deadline)
    except NotFound:
        raise UpdateError("The update has no signature, so it was refused.") from None
    verify_signature(raw, sig, keys)  # before anything in it is trusted
    m = parse_manifest(raw)
    if parse_version(m.version) <= current:
        return None  # never a downgrade, never a reinstall
    if m.min_version and current < parse_version(m.min_version):
        cur = ".".join(map(str, current))
        raise UpdateError(f"Nova {m.version} needs version {m.min_version} or newer first (this is {cur}).")
    return m


# ------------------------------------------------------------------ release files
def _excluded(rel: str, is_dir: bool) -> bool:
    parts = rel.split("/")
    if any(p in EXCLUDE_DIRS for p in parts):
        return True
    if any("/".join(parts[: i + 1]) in EXCLUDE_PATHS for i in range(len(parts))):
        return True
    name = parts[-1]
    if not is_dir and (name in EXCLUDE_NAMES or name.startswith(".env") or name.endswith(EXCLUDE_SUFFIXES)):
        return True
    return False


def tracked(root: Path) -> set[str] | None:
    """Relative paths of the files git tracks in a checkout; None when root is a plain folder."""
    if not (Path(root) / ".git").exists():
        return None
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return {p for p in out.stdout.decode().split("\0") if p}


def release_files(root: Path, skip: Path | None = None) -> list[str]:
    """Relative paths of the files a release carries, sorted. Links are left out, and in a git checkout so is
    everything git does not track (build products, local files)."""
    root = Path(root).resolve()
    skip_r = Path(skip).resolve() if skip else None
    known, out = tracked(root), []
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        rel_dir = here.relative_to(root).as_posix()
        keep = []
        for d in sorted(dirnames):
            rel = d if rel_dir == "." else f"{rel_dir}/{d}"
            full = here / d
            if full.is_symlink() or _excluded(rel, True) or (skip_r and full.resolve() == skip_r):
                continue
            keep.append(d)
        dirnames[:] = keep
        for f in sorted(filenames):
            rel = f if rel_dir == "." else f"{rel_dir}/{f}"
            full = here / f
            if full.is_symlink() or not full.is_file() or _excluded(rel, False) or (known is not None and rel not in known):
                continue
            out.append(rel)
    return sorted(out)


def _secret_scan(root: Path, files: list[str]) -> None:
    for rel in files:
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if secrets_in(text):
            raise UpdateError(f"{rel} looks like it holds a key or token, so the release was not built.")


def _sha256_file(path: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def build(out: Path | str | None = None, root: Path | str | None = None, notes: str = "",
          min_version: str = "") -> dict:
    """Write nova-<version>.tar.gz and an unsigned nova-update.json into `out`.

    The version is the source tree's VERSION file. A stale signature is removed."""
    root = Path(root or ROOT).resolve()
    out = Path(out).expanduser() if out else updates_dir() / "feed"
    out.mkdir(parents=True, exist_ok=True)
    version = (root / VERSION_FILE).read_text(encoding="utf-8").strip() if (root / VERSION_FILE).exists() else ""
    parse_version(version)
    if min_version:
        parse_version(min_version)
        if parse_version(min_version) > parse_version(version):
            raise UpdateError("min_version cannot be newer than the version being built.")
    if len(notes) > MAX_NOTES:
        raise UpdateError(f"Release notes must be under {MAX_NOTES} characters.")
    files = release_files(root, skip=out)
    for need in (VERSION_FILE, "nova.py"):
        if need not in files:
            raise UpdateError(f"{root} has no {need}, so it is not a Nova source tree.")
    _secret_scan(root, files)
    name = f"nova-{version}.tar.gz"
    fd, tmp = tempfile.mkstemp(dir=out, prefix=".build-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, \
                tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf:
            for rel in files:
                full = root / rel
                st = full.stat()
                ti = tarfile.TarInfo(rel)
                ti.size = st.st_size
                ti.mtime = int(st.st_mtime)
                ti.mode = 0o755 if st.st_mode & 0o111 else 0o644
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = ""
                with open(full, "rb") as fh:
                    tf.addfile(ti, fh)
        os.chmod(tmp, 0o644)  # a feed may be served by a web server
        os.replace(tmp, out / name)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    digest, size = _sha256_file(out / name)
    manifest = {
        "schema": 1, "app": "nova", "version": version, "min_version": min_version, "archive": name,
        "size": size, "sha256": digest, "notes": notes,
        "published": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with contextlib.suppress(FileNotFoundError):
        (out / SIGNATURE_NAME).unlink()  # the manifest changed: the old signature is void
    return {"ok": True, "message": f"Built Nova {version} ({len(files)} files, {size} bytes) in {out}. "
            "Sign it next.", "folder": str(out), "version": version, "archive": name}


def stage(out: Path | str, root: Path | str | None = None) -> dict:
    """Copy the release files of the source tree into `out` (for the DMG)."""
    root = Path(root or ROOT).resolve()
    out = Path(out).expanduser()
    if out.exists() and any(out.iterdir()):
        raise UpdateError(f"{out} is not empty.")
    files = release_files(root, skip=out)
    _secret_scan(root, files)
    for rel in files:
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dest, follow_symlinks=False)
    return {"ok": True, "message": f"Staged {len(files)} files into {out}.", "files": len(files)}


# --------------------------------------------------------------------- signing key
def _read_signing_key(path: Path) -> bytes:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        seed = base64.b64decode(data["seed"], validate=True)
        if data.get("kind") != KEY_KIND or len(seed) != 32:
            raise ValueError
    except FileNotFoundError:
        raise UpdateError(f"No signing key at {path}. Make one with: python -m novakit.setup.update keygen") from None
    except (OSError, ValueError, KeyError, TypeError, binascii.Error):
        raise UpdateError(f"The signing key at {path} is not readable.") from None
    if path.stat().st_mode & 0o077:
        raise UpdateError(f"The signing key at {path} can be read by others. Run: chmod 600 {path}")
    return seed


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def keygen(path: Path | str | None = None, force: bool = False, add_public: bool = False,
           keys_file: Path | str | None = None, root: Path | str | None = None) -> dict:
    """Make the publisher's Ed25519 signing key (file mode 600, outside the repo). The
    private key is never printed; the public key is returned and may be added to
    update_keys.json."""
    path = Path(path).expanduser() if path else SIGNING_KEY
    if _inside(path, Path(root or ROOT)):
        raise UpdateError("Keep the signing key outside the Nova folder, so it never ships in a release.")
    if path.exists() and not force:
        raise UpdateError(f"A signing key already exists at {path}. Use --force to replace it "
                          "(updates signed with the old key will then need the old public key).")
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    seed = os.urandom(32)
    pub = base64.b64encode(ed25519_public(seed)).decode()
    body = json.dumps({"kind": KEY_KIND, "schema": 1, "seed": base64.b64encode(seed).decode(), "public": pub})
    if force:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body + "\n")
    os.chmod(path, 0o600)
    msg = f"Made a signing key at {path} (mode 600). Public key: {pub}"
    if add_public:
        kf = Path(keys_file) if keys_file else KEYS_FILE
        add_public_key(pub, kf)
        msg += f". Added it to {kf}."
    return {"ok": True, "message": msg, "public_key": pub, "path": str(path)}


def add_public_key(pub_b64: str, keys_file: Path | str | None = None) -> None:
    kf = Path(keys_file) if keys_file else KEYS_FILE
    raw = base64.b64decode(pub_b64, validate=True)
    if len(raw) != 32 or _decompress(raw) is None:
        raise UpdateError("That is not an Ed25519 public key.")
    try:
        data = json.loads(kf.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {"schema": 1, "keys": []}
    except (OSError, ValueError):
        raise UpdateError(f"{kf} is damaged; fix it by hand.") from None
    keys = data.setdefault("keys", [])
    if any(isinstance(k, dict) and k.get("ed25519") == pub_b64 for k in keys):
        return
    keys.append({"id": datetime.now().strftime("%Y-%m"), "ed25519": pub_b64})
    kf.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def sign(folder: Path | str | None = None, key: Path | str | None = None,
         keys_file: Path | str | None = None) -> dict:
    """Sign folder/nova-update.json into nova-update.json.sig, after checking that the
    archive next to it matches the manifest."""
    folder = Path(folder).expanduser() if folder else updates_dir() / "feed"
    raw = (folder / MANIFEST_NAME).read_bytes() if (folder / MANIFEST_NAME).exists() else None
    if raw is None:
        raise UpdateError(f"No {MANIFEST_NAME} in {folder}. Run build first.")
    m = parse_manifest(raw)
    digest, size = _sha256_file(folder / m.archive) if (folder / m.archive).exists() else ("", 0)
    if (digest, size) != (m.sha256, m.size):
        raise UpdateError(f"{m.archive} in {folder} does not match the manifest. Run build again.")
    seed = _read_signing_key(Path(key).expanduser() if key else SIGNING_KEY)
    sig = ed25519_sign(seed, raw)
    pub = ed25519_public(seed)
    (folder / SIGNATURE_NAME).write_text(base64.b64encode(sig).decode() + "\n", encoding="utf-8")
    msg = f"Signed Nova {m.version} in {folder}."
    if pub not in load_keys(Path(keys_file) if keys_file else None):
        msg += (" Note: this key's public key is not in update_keys.json yet, so this copy of Nova "
                "would refuse the update until it is added.")
    return {"ok": True, "message": msg, "version": m.version}


# -------------------------------------------------------------------- the archive
def _safe_name(raw: str) -> str:
    """A safe relative path, or UpdateError. No absolute paths, no '..', no protected folders."""
    bad = f"The update holds an unsafe path ({raw!r}), so it was refused."
    if not raw or "\x00" in raw or "\\" in raw or raw.startswith("/") or len(raw) > 1024:
        raise UpdateError(bad)
    name = raw[2:] if raw.startswith("./") else raw
    parts = name.rstrip("/").split("/")
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise UpdateError(bad)
    if _excluded("/".join(parts), True) or any(p in EXCLUDE_DIRS for p in parts):
        raise UpdateError(f"The update would write into a protected place ({raw!r}), so it was refused.")
    return "/".join(parts)


def scan_archive(path: Path, expected_version: str) -> list[tuple[str, tarfile.TarInfo]]:
    """Every regular file in the archive with its safe name. Refuses links, devices,
    unsafe or duplicate paths, too many files or too many bytes, and an archive whose
    VERSION is not `expected_version` or that has no nova.py."""
    files: list[tuple[str, tarfile.TarInfo]] = []
    seen: set[str] = set()
    total = 0
    try:
        with tarfile.open(path, "r:gz") as tf:
            count = 0
            for ti in tf:
                count += 1
                if count > MAX_MEMBERS:
                    raise UpdateError("The update holds too many files, so it was refused.")
                name = _safe_name(ti.name)
                if ti.isdir():
                    continue
                if not ti.isreg():
                    raise UpdateError(f"The update holds a link or special file ({name}), so it was refused.")
                if name in seen:
                    raise UpdateError(f"The update holds {name} twice, so it was refused.")
                seen.add(name)
                total += ti.size
                if total > MAX_UNPACKED_BYTES:
                    raise UpdateError("The update unpacks to more than allowed, so it was refused.")
                files.append((name, ti))
            dirs = {n.rsplit("/", 1)[0] for n in seen if "/" in n}
            clash = sorted(n for n in seen if n in dirs)
            if clash:
                raise UpdateError(f"The update has {clash[0]} as both a file and a folder, so it was refused.")
            vt = next((ti for n, ti in files if n == VERSION_FILE), None)
            if vt is None or "nova.py" not in seen:
                raise UpdateError("The update is not a Nova source tree (no VERSION or nova.py), so it was refused.")
            fh = tf.extractfile(vt)
            got = fh.read(64).decode("utf-8", "replace").strip() if fh else ""
            if got != expected_version:
                raise UpdateError(f"The update's files are version {got or '?'}, not {expected_version}, "
                                  "so it was refused.")
    except (tarfile.TarError, OSError, EOFError, gzip.BadGzipFile) as exc:
        raise UpdateError(f"The update archive is not readable ({type(exc).__name__}), so it was refused.") from None
    return files


def _download(feed: Feed, m: Manifest, data: Path, timeout: float, deadline: float | None) -> Path:
    """Stream the archive with the manifest's size as a hard cap; keep it only when the
    SHA-256 matches. A failed download leaves no file."""
    dl = updates_dir(data) / "downloads"
    dl.mkdir(mode=0o700, parents=True, exist_ok=True)
    final = dl / m.archive
    fd, part = tempfile.mkstemp(prefix=".download-", suffix=".part", dir=dl)
    ok = False
    try:
        digest, got = hashlib.sha256(), 0
        with os.fdopen(fd, "wb") as fh:
            for chunk in _chunks(feed, m.archive, timeout, deadline):
                got += len(chunk)
                if got > m.size:
                    raise UpdateError("The download was larger than the signed manifest says, "
                                      "so it was refused and deleted.")
                digest.update(chunk)
                fh.write(chunk)
        if got != m.size:
            raise UpdateError("The download stopped early or is the wrong size. Try again.")
        if digest.hexdigest() != m.sha256:
            raise UpdateError("The download does not match the signed manifest (SHA-256), "
                              "so it was refused and deleted.")
        os.replace(part, final)
        ok = True
    except NotFound:
        raise UpdateError(f"The update's archive {m.archive} is missing from the feed.") from None
    finally:
        if not ok:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(part)
    return final


# -------------------------------------------------------------- install and restore
def _backup_dir(data: Path, version: str) -> Path:
    return updates_dir(data) / "backups" / version


def _write_atomic(dest: Path, src_fh, mode: int) -> None:
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix="." + dest.name + ".nova-update-")
    try:
        with os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(src_fh, out, 1 << 20)
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _restore(root: Path, backup: Path, record: dict) -> list[str]:
    """Put back every replaced file, remove every added file and created folder.
    Returns the paths that could not be restored."""
    failed = []
    files = backup / "files"
    for rel in record.get("replaced", []):
        src = files / rel
        try:
            if src.is_symlink():
                dest = root / rel
                with contextlib.suppress(FileNotFoundError):
                    dest.unlink()
                os.symlink(os.readlink(src), dest)
                continue
            mode = src.stat().st_mode & 0o777
            with open(src, "rb") as fh:
                _write_atomic(root / rel, fh, mode)
            os.utime(root / rel, (src.stat().st_atime, src.stat().st_mtime))
        except OSError:
            failed.append(rel)
    for rel in record.get("removed", []):          # modules the update took away: back where they were
        src = files / rel
        try:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            with open(src, "rb") as fh:
                _write_atomic(root / rel, fh, src.stat().st_mode & 0o777)
        except OSError:
            failed.append(rel)
    for rel in record.get("added", []):
        try:
            (root / rel).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            failed.append(rel)
    for rel in sorted(record.get("dirs_created", []), key=lambda r: -r.count("/")):
        d = root / rel
        with contextlib.suppress(OSError):
            shutil.rmtree(d / "__pycache__")  # made by Python after the install, nothing else
        with contextlib.suppress(OSError):
            d.rmdir()
    return failed


def _apply(root: Path, archive: Path, files: list[tuple[str, tarfile.TarInfo]], data: Path,
           from_version: str, to_version: str) -> None:
    """Back up what will be replaced, then write the new files. On failure, put the backup back."""
    root_r = root.resolve()
    replaced, added, dirs_created = [], [], set()
    for name, _ti in files:
        target = root / name
        parent = target.parent.resolve()
        if parent != root_r and root_r not in parent.parents:
            raise UpdateError(f"{name} would be written outside the Nova folder, so the update was refused.")
        if target.is_dir() and not target.is_symlink():
            raise UpdateError(f"{name} is a folder in this copy of Nova, so the update was refused.")
        if target.exists() or target.is_symlink():
            replaced.append(name)
        else:
            added.append(name)
            p = target.parent
            while p != root and not p.exists():
                dirs_created.add(p.relative_to(root).as_posix())
                p = p.parent
            if p != root and not p.is_dir():
                raise UpdateError(f"{p.relative_to(root)} is a file in this copy of Nova, so the update was refused.")
    # Python modules this copy has that the release no longer carries: left behind they would still import
    # (a module removed in the source lived on in every updated copy). Only .py files the release format
    # would carry are removed, and each is backed up first, so a rollback puts it back.
    new = {name for name, _ti in files}
    removed = [rel for rel in release_files(root) if rel.endswith(".py") and rel not in new]
    backup = _backup_dir(data, from_version)
    if backup.exists():
        shutil.rmtree(backup)
    (backup / "files").mkdir(parents=True)
    with contextlib.suppress(OSError):
        os.chmod(backup, 0o700)
    for name in replaced + removed:
        dest = backup / "files" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, dest, follow_symlinks=False)
    record = {"schema": 1, "from": from_version, "to": to_version, "time": time.time(), "root": str(root_r),
              "replaced": replaced, "added": added, "removed": removed, "dirs_created": sorted(dirs_created)}
    _write_json(backup / "backup.json", record)  # before the first file is touched
    try:
        with tarfile.open(archive, "r:gz") as tf:
            for name, ti in files:
                dest = root / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(ti)
                if src is None:
                    raise UpdateError(f"{name} could not be read from the update.")
                _write_atomic(dest, src, 0o755 if ti.mode & 0o111 else 0o644)
        for rel in removed:
            (root / rel).unlink()
    except Exception as exc:
        failed = _restore(root, backup, record)
        why = str(exc) if isinstance(exc, UpdateError) else type(exc).__name__
        if failed:
            raise UpdateError(f"The update could not be written ({why}), and {len(failed)} files could not be put "
                              f"back (first: {failed[0]}). The backup is in {backup}.") from None
        raise UpdateError(f"The update could not be written ({why}). Nothing was changed: "
                          "every file was put back.") from None


# ----------------------------------------------------------------------- public API
# ---------------------------------------------------------------------------- git
RELEASES = "https://github.com/abdulmunimjemal/nova/releases"


def _git(root: Path, *args: str, timeout: float = 60) -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"git did not answer ({type(exc).__name__}).") from None
    if r.returncode:
        said = (r.stderr or r.stdout).strip().splitlines()
        raise UpdateError(f"git could not do it: {said[-1] if said else 'no reason given'}")
    return r.stdout.strip()


def upstream(root: Path) -> str:
    """The branch this copy follows, like "origin/main". Empty: not a clone, or it follows nothing."""
    if not (root / ".git").exists():
        return ""
    try:
        return _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    except UpdateError:
        return ""


def _git_news(root: Path) -> str:
    """The newer version its repository has, or empty."""
    branch = upstream(root)
    if not branch:
        raise UpdateError(f"This copy was not cloned with git. The newest installer is at {RELEASES}")
    _git(root, "fetch", "--quiet")
    there = _git(root, "show", f"{branch}:{VERSION_FILE}")
    return there if parse_version(there) > parse_version(read_version(root)) else ""


def _git_install(root: Path, build=None) -> dict:
    was, new = read_version(root), _git_news(root)
    if not new:
        return {"ok": False, "restart_needed": False, "message": f"Nova is up to date (version {was}). Nothing was installed."}
    _git(root, "merge", "--ff-only", "--quiet", "@{upstream}")         # refuses, and changes nothing, when the user's own changes are in the way
    r = (build or subprocess.run)(["/bin/bash", str(root / "install.sh")], cwd=root, capture_output=True, text=True, timeout=1800)
    if r.returncode:
        said = (r.stderr or r.stdout or "").strip().splitlines()
        raise UpdateError(f"Nova {new} is here, but building it failed: {said[-1] if said else 'no reason given'}. Run ./install.sh in {root}")
    return {"ok": True, "restart_needed": True, "message": f"Installed Nova {new} (was {was}). Restart Nova to use it."}


def _fail(result: dict, exc: BaseException, key: str) -> dict:
    result[key] = str(exc) if isinstance(exc, UpdateError) else f"Something went wrong ({type(exc).__name__})."
    return result


def status(*, root: Path | str | None = None) -> dict:
    """{"version", "previous", "can_rollback", "source", "last_check"}. Never raises."""
    out = {"version": read_version(Path(root) if root else None), "previous": None, "can_rollback": False,
           "source": "", "last_check": None}
    try:
        data = data_dir()
        state = load_state(data)
        prev = state.get("previous") if isinstance(state.get("previous"), str) else None
        out["previous"] = prev
        out["can_rollback"] = bool(prev) and _rollback_record(data, prev, out["version"]) is not None
        lc = state.get("last_check")
        out["last_check"] = float(lc) if isinstance(lc, (int, float)) and not isinstance(lc, bool) else None
        try:
            here = Path(root) if root else ROOT
            out["source"] = (resolve_feed(None, data).describe() if load_keys() or configured_source(data) else
                             f"git ({upstream(here)})" if upstream(here) else RELEASES)
        except UpdateError as exc:
            out["source"] = f"{configured_source(data)} (refused: {exc})"
    except Exception:  # noqa: BLE001 - status never raises
        pass
    return out


def check(timeout: float = TIMEOUT, *, root: Path | str | None = None, source: str | None = None,
          keys_file: Path | str | None = None) -> dict:
    """{"ok", "available", "version", "notes", "error"}. Reads the feed once. Never raises."""
    out = {"ok": False, "available": False, "version": None, "notes": "", "error": ""}
    data = None
    try:
        data = data_dir()
        current = parse_version(read_version(Path(root) if root else None))
        keys = load_keys(Path(keys_file) if keys_file else None)
        if not keys:
            if source or configured_source(data):
                raise UpdateError("This copy of Nova has no update key, so it cannot verify updates from there.")
            new = _git_news(Path(root) if root else ROOT)
            out.update(ok=True, available=bool(new), version=new or None)
            return out
        feed = resolve_feed(source, data)
        m = _find(feed, current, keys, float(timeout), time.monotonic() + max(float(timeout), 1.0) * 3)
        out["ok"] = True
        if m is not None:
            out.update(available=True, version=m.version, notes=m.notes)
    except Exception as exc:  # noqa: BLE001 - never raises
        _fail(out, exc, "error")
        out["ok"] = False
    finally:
        if data is not None:
            with contextlib.suppress(Exception):
                _save_state(data, last_check=time.time())
    return out


def install(timeout: float = 60, *, root: Path | str | None = None, source: str | None = None,
            keys_file: Path | str | None = None) -> dict:
    """Check again, download, verify, back up and install. {"ok", "message", "restart_needed"}.
    Never restarts Nova and never raises."""
    out = {"ok": False, "message": "", "restart_needed": False}
    try:
        data = data_dir()
        root_p = Path(root).resolve() if root else ROOT
        with _lock(data):
            current_s = read_version(root_p)
            current = parse_version(current_s)
            keys = load_keys(Path(keys_file) if keys_file else None)
            if not keys:
                if source or configured_source(data):
                    raise UpdateError("This copy of Nova has no update key, so it cannot verify updates from there.")
                _save_state(data, last_check=time.time())
                return _git_install(root_p)
            feed = resolve_feed(source, data)
            deadline = time.monotonic() + float(timeout)
            m = _find(feed, current, keys, min(TIMEOUT, float(timeout)), deadline)
            _save_state(data, last_check=time.time())
            if m is None:
                out["message"] = f"Nova is up to date (version {current_s}). Nothing was installed."
                return out
            archive = _download(feed, m, data, min(TIMEOUT, float(timeout)), deadline)
            try:
                files = scan_archive(archive, m.version)
                _apply(root_p, archive, files, data, current_s, m.version)
            finally:
                with contextlib.suppress(OSError):
                    archive.unlink()
            _save_state(data, installed=m.version, previous=current_s, installed_at=time.time(),
                        launches=0, failures=0, healthy=False)
        out.update(ok=True, restart_needed=True,
                   message=f"Installed Nova {m.version} (was {current_s}). Restart Nova to use it. "
                           f"You can go back to {current_s} from the menu.")
    except Exception as exc:  # noqa: BLE001 - never raises
        _fail(out, exc, "message")
    return out


def _rollback_record(data: Path, previous: str, current: str) -> dict | None:
    try:
        record = json.loads((_backup_dir(data, previous) / "backup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("from") != previous or record.get("to") != current:
        return None
    return record


def rollback(*, root: Path | str | None = None) -> dict:
    """Restore the backup taken by the last install. {"ok", "message", "restart_needed"}.
    Never restarts Nova and never raises."""
    out = {"ok": False, "message": "", "restart_needed": False}
    try:
        data = data_dir()
        root_p = Path(root).resolve() if root else ROOT
        with _lock(data):
            state = load_state(data)
            prev = state.get("previous")
            if not isinstance(prev, str) or not prev:
                raise UpdateError("There is no earlier version to go back to.")
            current = read_version(root_p)
            backup = _backup_dir(data, prev)
            if not (backup / "backup.json").exists():
                raise UpdateError(f"The backup of Nova {prev} is no longer on this Mac.")
            record = _rollback_record(data, prev, current)
            if record is None:
                raise UpdateError(f"Nova is now version {current}, not the one the backup of {prev} was taken "
                                  "for, so going back was refused to avoid undoing other changes.")
            if Path(record.get("root", str(root_p))).resolve() != root_p:
                raise UpdateError("The backup belongs to another Nova folder, so going back was refused.")
            failed = _restore(root_p, backup, record)
            if failed:
                raise UpdateError(f"{len(failed)} files could not be put back (first: {failed[0]}). "
                                  f"The backup is still in {backup}.")
            back = read_version(root_p)
            shutil.rmtree(backup, ignore_errors=True)
            _save_state(data, installed=back, previous=None, installed_at=time.time(),
                        launches=0, failures=0, healthy=True)
        out.update(ok=True, restart_needed=True, message=f"Went back to Nova {back}. Restart Nova to use it.")
    except Exception as exc:  # noqa: BLE001 - never raises
        _fail(out, exc, "message")
    return out


# ------------------------------------------------------- daily check and health
def should_check_daily(now: float | None = None) -> bool:
    """Freefall's rule for the daily check: off (the default) means never; on means at
    most once a day (or again when the clock went backwards). A click always checks."""
    try:
        data = data_dir()
        if _settings(data).get("check_daily") is not True:
            return False
        last = load_state(data).get("last_check")
        if not isinstance(last, (int, float)) or isinstance(last, bool):
            return True
        now = time.time() if now is None else now
        return now - last >= DAILY_SECONDS or now < last
    except Exception:  # noqa: BLE001
        return False


def record_start(ok: bool, *, root: Path | str | None = None) -> dict:
    """Freefall's health watch after an update: one good start confirms the new version;
    two failed starts in a row offer going back. {"pending", "failures", "offer_rollback"}."""
    out = {"pending": False, "failures": 0, "offer_rollback": False}
    try:
        data = data_dir()
        version = read_version(Path(root) if root else None)
        with _lock(data):
            s = load_state(data)
            if s.get("installed") != version or s.get("healthy") or not s.get("previous"):
                return out
            if ok:
                _save_state(data, healthy=True, failures=0)
                return out
            failures = int(s.get("failures") or 0) + 1
            _save_state(data, failures=failures)
        offer = failures >= FAILURES_BEFORE_ROLLBACK and _rollback_record(data, s["previous"], version) is not None
        out.update(pending=True, failures=failures, offer_rollback=offer)
    except Exception:  # noqa: BLE001
        pass
    return out


# ----------------------------------------------------------------------------- CLI
def _sentence(cmd: str, out: dict) -> str:
    if cmd == "status":
        prev = f", can go back to {out['previous']}" if out["can_rollback"] else ""
        last = (datetime.fromtimestamp(out["last_check"]).strftime("%Y-%m-%d %H:%M")
                if out["last_check"] else "never")
        return f"Nova {out['version']}{prev}. Updates from {out['source']}. Last check: {last}."
    if cmd == "check":
        if out["error"]:
            return out["error"]
        if out["available"]:
            return f"Nova {out['version']} is available." + (f" Notes: {out['notes']}" if out["notes"] else "")
        return "Nova is up to date."
    return out.get("message") or out.get("error") or ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m novakit.setup.update", description="Nova's signed updates and rollback.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, text in (("status", "show the version, the previous one and the update source"),
                       ("check", "say whether a verified newer version is in the feed"),
                       ("install", "install the verified newer version (no restart)"),
                       ("rollback", "go back to the version before the last install (no restart)")):
        sp = sub.add_parser(name, help=text)
        sp.add_argument("--json", action="store_true", help="print one JSON object")
        if name in ("check", "install"):
            sp.add_argument("--source", help="feed folder or https URL (default: the setting)")
    kg = sub.add_parser("keygen", help="make the publisher's signing key (kept outside the repo, mode 600)")
    kg.add_argument("--key", help=f"where to write it (default {SIGNING_KEY})")
    kg.add_argument("--force", action="store_true", help="replace an existing key")
    kg.add_argument("--add-public", action="store_true", help="also add the public key to update_keys.json")
    sg = sub.add_parser("sign", help="sign the manifest in a feed folder")
    sg.add_argument("folder", nargs="?", help="feed folder (default DATA/updates/feed)")
    sg.add_argument("--key", help=f"signing key (default {SIGNING_KEY})")
    bd = sub.add_parser("build", help="make the archive and manifest of a source tree into a folder")
    bd.add_argument("--out", help="output folder (default DATA/updates/feed)")
    bd.add_argument("--root", help="the Nova source tree to release (default: this one)")
    bd.add_argument("--notes", default="", help="release notes")
    bd.add_argument("--min-version", default="", help="oldest version that may install this one")
    st = sub.add_parser("stage", help="copy the release files into an empty folder (used by the DMG build)")
    st.add_argument("out")
    st.add_argument("--root", help="the Nova source tree (default: this one)")
    args = ap.parse_args(argv)

    if args.cmd in ("status", "check", "install", "rollback"):
        if args.cmd == "status":
            out = status()
        elif args.cmd == "check":
            out = check(source=args.source)
        elif args.cmd == "install":
            out = install(source=args.source)
        else:
            out = rollback()
        print(json.dumps(out, sort_keys=True) if args.json else _sentence(args.cmd, out))
        return 0 if out.get("ok", True) else 1
    try:
        if args.cmd == "keygen":
            out = keygen(args.key, force=args.force, add_public=args.add_public)
        elif args.cmd == "sign":
            out = sign(args.folder, args.key)
        elif args.cmd == "build":
            out = build(args.out, args.root, notes=args.notes, min_version=args.min_version)
        else:
            out = stage(args.out, args.root)
    except (UpdateError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(out["message"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
