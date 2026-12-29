"""Reaching the update source: where the feed is, the TLS and redirect rules, and reading a signed manifest or an asset within its limits."""
from __future__ import annotations

import http.client
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator
from urllib.parse import quote, unquote, urljoin, urlsplit
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.setup.update_base import (
    MANIFEST_NAME,
    MAX_MANIFEST_BYTES,
    MAX_REDIRECTS,
    MAX_SIGNATURE_BYTES,
    Manifest,
    NotFound,
    SIGNATURE_NAME,
    TIMEOUT,
    USER_AGENT,
    UpdateError,
    configured_source,
    data_dir,
    parse_manifest,
    parse_version,
    updates_dir,
    verify_signature,
)


# ---------------------------------------------------------------------------- feed
@dataclass(frozen=True)
class Feed:
    kind: str  # "local" or "https"
    location: str  # a folder path, or a base URL without the trailing slash
    default: bool = False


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
