"""What every part of the updater shares: the limits and file names, the errors, versions, where updates and their state live, the trusted keys, and the signed manifest."""
from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.core import paths
from novakit.setup.update_crypto import decompress_point, ed25519_verify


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


class UpdateError(Exception):
    """A refusal or failure, in plain words for the user."""


class NotFound(UpdateError):
    """The feed has no such file."""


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
        if len(key) != 32 or decompress_point(key) is None:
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
