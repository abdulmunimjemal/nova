"""Making a release: which files go in, the secret scan, the manifest, signing keys and the signature."""
from __future__ import annotations

import base64
import binascii
import contextlib
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.safety.secret_scan import secrets_in
from novakit.setup.update_crypto import decompress_point, ed25519_public, ed25519_sign
from novakit.setup.update_base import (
    KEYS_FILE,
    KEY_KIND,
    MANIFEST_NAME,
    MAX_NOTES,
    ROOT,
    SIGNATURE_NAME,
    SIGNING_KEY,
    UpdateError,
    VERSION_FILE,
    load_keys,
    parse_manifest,
    parse_version,
    updates_dir,
)


# What a release leaves out, and what an update may never write into.
EXCLUDE_DIRS = frozenset({
    ".venv", "venv", "__pycache__", ".pytest_cache", ".scratch", ".git", ".mypy_cache",
    ".ruff_cache", "node_modules", ".idea", ".vscode", ".claude",   # .claude: agent settings and worktrees
})


EXCLUDE_PATHS = frozenset({"bench/results", "audio/nova_audio", "dist", "build"})
EXCLUDE_NAMES = frozenset({".DS_Store", ".env"})
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".key", ".pem", ".p12", ".dmg", ".part", ".bak")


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
    if len(raw) != 32 or decompress_point(raw) is None:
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
