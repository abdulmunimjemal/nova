"""Applying a release: checking the archive, downloading it, and replacing the install with a way back."""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import os
import shutil
import tarfile
import tempfile
import time
from pathlib import Path
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.setup.update_release import EXCLUDE_DIRS, _excluded, release_files
from novakit.setup.update_base import (
    MAX_MEMBERS,
    MAX_UNPACKED_BYTES,
    Manifest,
    NotFound,
    UpdateError,
    VERSION_FILE,
    _write_json,
    updates_dir,
)
from novakit.setup.update_net import Feed, _chunks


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
