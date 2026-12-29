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
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.setup.update_release import build, keygen, sign, stage
from novakit.setup.update_apply import _apply, _backup_dir, _download, _restore, scan_archive
from novakit.setup.update_base import (
    DAILY_SECONDS,
    FAILURES_BEFORE_ROLLBACK,
    ROOT,
    SIGNING_KEY,
    TIMEOUT,
    UpdateError,
    VERSION_FILE,
    _lock,
    _save_state,
    _settings,
    configured_source,
    data_dir,
    load_keys,
    load_state,
    parse_version,
    read_version,
)
from novakit.setup.update_net import _find, resolve_feed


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


# ----------------------------------------------------------------------- public API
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
            out["source"] = (resolve_feed(None, data).location if load_keys() or configured_source(data) else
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
