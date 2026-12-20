"""Offline tests for novakit/setup/update.py: signing, verifying, refusals, install and rollback.

Every test uses temp folders: NOVA_DATA_DIR points at a temp DATA folder and every
install or rollback gets a temp source root, so the real Nova folder and DATA are
never touched.
"""
import base64
import io
import json
import subprocess
import os
import stat
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.setup import update as u  # noqa: E402


# ------------------------------------------------------------------------ helpers
def write(root: Path, rel: str, text: str, mode: int = 0o644) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.chmod(p, mode)


def snapshot(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
    return out


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("NOVA_DATA_DIR", str(data))
    src = tmp_path / "src"  # the "installed" Nova
    write(src, "VERSION", "1.0.0\n")
    write(src, "nova.py", "print('old nova')\n")
    write(src, "a.py", "A = 1\n")
    write(src, "pkg/b.py", "B = 1\n")
    write(src, "keep.txt", "a local file of the user's\n")
    write(src, ".venv/bin/python", "not touched\n")
    write(src, "run.sh", "#!/bin/sh\necho old\n", 0o755)
    rel = tmp_path / "rel"  # the next release
    write(rel, "VERSION", "1.0.1\n")
    write(rel, "nova.py", "print('new nova')\n")
    write(rel, "a.py", "A = 2\n")
    write(rel, "pkg/b.py", "B = 2\n")
    write(rel, "newpkg/deep/c.py", "C = 1\n")
    write(rel, "run.sh", "#!/bin/sh\necho new\n", 0o755)
    write(rel, ".venv/bin/python", "must not ship\n")
    write(rel, "__pycache__/x.pyc", "junk")
    write(rel, "bench/results/r.json", "{}")
    keydir = tmp_path / "secret"
    keys_file = tmp_path / "update_keys.json"
    k = u.keygen(keydir / "nova-update.key", root=src)
    u.add_public_key(k["public_key"], keys_file)
    feed = tmp_path / "feed"
    return {"tmp": tmp_path, "data": data, "src": src, "rel": rel, "key": keydir / "nova-update.key",
            "keys": keys_file, "feed": feed}


def release(env, version=None, notes="Faster replies.", min_version="") -> None:
    if version:
        write(env["rel"], "VERSION", version + "\n")
    u.build(env["feed"], env["rel"], notes=notes, min_version=min_version)
    u.sign(env["feed"], env["key"], keys_file=env["keys"])


def resign(env, manifest: dict) -> None:
    (env["feed"] / u.MANIFEST_NAME).write_text(json.dumps(manifest))
    seed = u._read_signing_key(env["key"])
    sig = u.ed25519_sign(seed, (env["feed"] / u.MANIFEST_NAME).read_bytes())
    (env["feed"] / u.SIGNATURE_NAME).write_text(base64.b64encode(sig).decode())


def do_check(env, **kw):
    return u.check(root=env["src"], source=str(env["feed"]), keys_file=env["keys"], **kw)


def do_install(env, **kw):
    return u.install(root=env["src"], source=str(env["feed"]), keys_file=env["keys"], **kw)


# ---------------------------------------------------------------------- Ed25519
def test_ed25519_rfc8032_vector():
    sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pk = u.ed25519_public(sk)
    assert pk.hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    sig = u.ed25519_sign(sk, b"")
    assert sig.hex() == ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e3970"
                         "1cf9b46bd25bf5f0595bbe24655141438e7a100b")
    assert u.ed25519_verify(pk, b"", sig)
    assert not u.ed25519_verify(pk, b"x", sig)
    bad = bytearray(sig)
    bad[5] ^= 1
    assert not u.ed25519_verify(pk, b"", bytes(bad))
    # s >= group order is refused (malleability)
    s = int.from_bytes(sig[32:], "little") + u._Q
    assert not u.ed25519_verify(pk, b"", sig[:32] + s.to_bytes(32, "little"))


# ------------------------------------------------------------ check and verify
def test_sign_verify_and_check(env):
    release(env)
    r = do_check(env)
    assert r == {"ok": True, "available": True, "version": "1.0.1", "notes": "Faster replies.", "error": ""}
    assert u.status(root=env["src"])["last_check"] is not None


def test_tampered_manifest_refused(env):
    release(env)
    m = json.loads((env["feed"] / u.MANIFEST_NAME).read_text())
    m["notes"] = "changed after signing"
    (env["feed"] / u.MANIFEST_NAME).write_text(json.dumps(m))
    r = do_check(env)
    assert not r["ok"] and not r["available"] and "not signed" in r["error"]
    before = snapshot(env["src"])
    assert not do_install(env)["ok"]
    assert snapshot(env["src"]) == before


def test_wrong_key_and_missing_signature_refused(env):
    release(env)
    other = env["tmp"] / "other.json"
    u.add_public_key(base64.b64encode(u.ed25519_public(b"\x07" * 32)).decode(), other)
    r = u.check(root=env["src"], source=str(env["feed"]), keys_file=other)
    assert not r["ok"] and "not signed" in r["error"]
    (env["feed"] / u.SIGNATURE_NAME).unlink()
    r = do_check(env)
    assert not r["ok"] and "no signature" in r["error"]


def test_no_key_means_no_verified_updates(env):
    release(env)
    r = u.check(root=env["src"], source=str(env["feed"]), keys_file=env["tmp"] / "none.json")
    assert r["ok"] is False and r["available"] is False and "no update key" in r["error"]
    r = u.install(root=env["src"], source=str(env["feed"]), keys_file=env["tmp"] / "none.json")
    assert r["ok"] is False and r["restart_needed"] is False


def test_never_downgrade_or_reinstall(env):
    for v in ("0.9.0", "1.0.0"):
        release(env, version=v)
        r = do_check(env)
        assert r["ok"] and not r["available"] and r["version"] is None
        before = snapshot(env["src"])
        r = do_install(env)
        assert not r["ok"] and "up to date" in r["message"] and not r["restart_needed"]
        assert snapshot(env["src"]) == before


def test_min_version(env):
    release(env, min_version="1.0.1")  # needs 1.0.1 first, this is 1.0.0
    r = do_check(env)
    assert not r["ok"] and "needs version 1.0.1" in r["error"]


def test_empty_default_feed_is_up_to_date(env):
    r = u.check(root=env["src"], keys_file=env["keys"])
    assert r == {"ok": True, "available": False, "version": None, "notes": "", "error": ""}
    r = u.check(root=env["src"], source=str(env["tmp"] / "missing"), keys_file=env["keys"])
    assert not r["ok"] and "does not exist" in r["error"]


def test_https_only_and_paths(env):
    for bad in ("http://example.com/feed", "ftp://example.com/x", "relative/folder",
                "https://user:pw@example.com/feed", "file://otherhost/x"):
        with pytest.raises(u.UpdateError):
            u.resolve_feed(bad, env["data"])
        r = u.check(root=env["src"], source=bad, keys_file=env["keys"])
        assert not r["ok"] and r["error"]
    f = u.resolve_feed("https://example.com/nova/nova-update.json", env["data"])
    assert f.kind == "https" and f.location == "https://example.com/nova"
    f = u.resolve_feed("file://" + str(env["feed"]), env["data"])
    assert f.kind == "local" and f.location == str(env["feed"])
    with pytest.raises(u.UpdateError):
        u._check_url("http://example.com/redirected")


# ------------------------------------------------------------ size and sha256
def test_size_cap_and_sha256(env):
    release(env)
    m = json.loads((env["feed"] / u.MANIFEST_NAME).read_text())
    before = snapshot(env["src"])
    resign(env, {**m, "size": m["size"] - 10})
    r = do_install(env)
    assert not r["ok"] and "larger than the signed manifest" in r["message"]
    resign(env, {**m, "sha256": "0" * 64})
    r = do_install(env)
    assert not r["ok"] and "SHA-256" in r["message"]
    resign(env, {**m, "size": u.MAX_ASSET_BYTES + 1})
    r = do_install(env)
    assert not r["ok"] and "manifest is not valid" in r["message"]
    assert snapshot(env["src"]) == before
    assert not list((env["data"] / "updates" / "downloads").glob("*"))  # nothing kept


def test_manifest_cap(env):
    release(env)
    (env["feed"] / u.MANIFEST_NAME).write_bytes(b" " * (u.MAX_MANIFEST_BYTES + 1))
    r = do_check(env)
    assert not r["ok"] and "larger than allowed" in r["error"]


# ------------------------------------------------------------ unsafe archives
def make_tar(path: Path, members: list) -> None:
    with tarfile.open(path, "w:gz") as tf:
        for m in members:
            ti = tarfile.TarInfo(m["name"])
            ti.type = m.get("type", tarfile.REGTYPE)
            data = m.get("data", b"")
            if ti.type == tarfile.REGTYPE:
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            else:
                ti.linkname = m.get("link", "")
                tf.addfile(ti)


BASE = [{"name": "VERSION", "data": b"1.0.1\n"}, {"name": "nova.py", "data": b"x"}]


@pytest.mark.parametrize("member", [
    {"name": "../evil.py", "data": b"x"},
    {"name": "/etc/evil", "data": b"x"},
    {"name": "a/../../evil", "data": b"x"},
    {"name": ".venv/bin/python", "data": b"x"},
    {"name": "pkg/__pycache__/m.pyc", "data": b"x"},
    {"name": "link.py", "type": tarfile.SYMTYPE, "link": "/etc/passwd"},
    {"name": "inside.py", "type": tarfile.SYMTYPE, "link": "nova.py"},
    {"name": "hard.py", "type": tarfile.LNKTYPE, "link": "nova.py"},
    {"name": "fifo", "type": tarfile.FIFOTYPE},
    {"name": "VERSION", "data": b"1.0.1\n"},  # duplicate
])
def test_unsafe_tar_members_refused(tmp_path, member):
    p = tmp_path / "bad.tar.gz"
    make_tar(p, BASE + [member])
    with pytest.raises(u.UpdateError):
        u.scan_archive(p, "1.0.1")


def test_archive_must_be_nova_and_match_version(tmp_path):
    p = tmp_path / "a.tar.gz"
    make_tar(p, BASE)
    assert [n for n, _ in u.scan_archive(p, "1.0.1")] == ["VERSION", "nova.py"]
    with pytest.raises(u.UpdateError, match="version 1.0.1, not 1.0.2"):
        u.scan_archive(p, "1.0.2")
    make_tar(p, [{"name": "VERSION", "data": b"1.0.1"}])
    with pytest.raises(u.UpdateError, match="not a Nova source tree"):
        u.scan_archive(p, "1.0.1")
    p.write_bytes(b"not a tar")
    with pytest.raises(u.UpdateError, match="not readable"):
        u.scan_archive(p, "1.0.1")


def test_signed_archive_with_link_is_refused_end_to_end(env):
    env["feed"].mkdir()
    arc = env["feed"] / "nova-1.0.1.tar.gz"
    make_tar(arc, BASE + [{"name": "a.py", "type": tarfile.SYMTYPE, "link": "/etc/passwd"}])
    digest, size = u._sha256_file(arc)
    resign(env, {"schema": 1, "app": "nova", "version": "1.0.1", "min_version": "", "archive": arc.name,
                 "size": size, "sha256": digest, "notes": "", "published": ""})
    before = snapshot(env["src"])
    r = do_install(env)
    assert not r["ok"] and "link" in r["message"]
    assert snapshot(env["src"]) == before


def test_symlinked_folder_in_tree_is_not_followed(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (env["src"] / "pkg2").symlink_to(outside)
    write(env["rel"], "pkg2/x.py", "X = 1\n")
    release(env)
    r = do_install(env)
    assert not r["ok"] and "outside the Nova folder" in r["message"]
    assert not list(outside.iterdir())


# ------------------------------------------------------------ install, rollback
def test_install_then_rollback_restores_files(env):
    release(env)
    before = snapshot(env["src"])
    r = do_install(env)
    assert r["ok"] and r["restart_needed"] and "1.0.1" in r["message"] and "Restart" in r["message"]
    after = snapshot(env["src"])
    assert after["VERSION"][0] == b"1.0.1\n" and after["a.py"][0] == b"A = 2\n"
    assert after["newpkg/deep/c.py"][0] == b"C = 1\n"
    assert after["run.sh"] == (b"#!/bin/sh\necho new\n", 0o755)
    assert after["keep.txt"] == before["keep.txt"]  # not in the release: left alone
    assert after[".venv/bin/python"] == before[".venv/bin/python"]  # .venv never shipped or touched
    assert "bench/results/r.json" not in after and "__pycache__/x.pyc" not in after
    backup = env["data"] / "updates" / "backups" / "1.0.0"
    assert (backup / "files" / "a.py").read_text() == "A = 1\n"
    assert not list((env["data"] / "updates" / "downloads").glob("*"))
    s = u.status(root=env["src"])
    assert s["version"] == "1.0.1" and s["previous"] == "1.0.0" and s["can_rollback"] is True

    r = u.rollback(root=env["src"])
    assert r == {"ok": True, "message": "Went back to Nova 1.0.0. Restart Nova to use it.", "restart_needed": True}
    assert snapshot(env["src"]) == before
    assert not (env["src"] / "newpkg").exists()
    s = u.status(root=env["src"])
    assert s["version"] == "1.0.0" and s["previous"] is None and s["can_rollback"] is False
    r = u.rollback(root=env["src"])
    assert not r["ok"] and "no earlier version" in r["message"]


def test_rollback_refused_when_tree_changed_since(env):
    release(env)
    assert do_install(env)["ok"]
    write(env["src"], "VERSION", "1.0.5\n")
    assert u.status(root=env["src"])["can_rollback"] is False
    r = u.rollback(root=env["src"])
    assert not r["ok"] and "1.0.5" in r["message"]


def test_failed_write_puts_everything_back(env, monkeypatch):
    release(env)
    before = snapshot(env["src"])
    real, calls = u._write_atomic, {"n": 0}

    def flaky(dest, src, mode):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError(28, "No space left on device")
        return real(dest, src, mode)

    monkeypatch.setattr(u, "_write_atomic", flaky)
    r = do_install(env)
    assert not r["ok"] and "Nothing was changed" in r["message"] and not r["restart_needed"]
    monkeypatch.setattr(u, "_write_atomic", real)
    assert snapshot(env["src"]) == before
    assert not (env["src"] / "newpkg").exists()


def test_status_shape(env):
    s = u.status(root=env["src"])
    assert set(s) == {"version", "previous", "can_rollback", "source", "last_check"}
    assert s["version"] == "1.0.0" and s["previous"] is None and s["can_rollback"] is False
    assert s["source"] == u.RELEASES and s["last_check"] is None
    (env["data"] / "settings.json").write_text(json.dumps({"updates": {"source": "http://plain.example"}}))
    assert "refused" in u.status(root=env["src"])["source"]


def test_api_never_raises(env, monkeypatch):
    monkeypatch.setattr(u, "load_keys", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert do_check(env)["ok"] is False
    assert do_install(env)["ok"] is False
    assert set(u.check(root=env["src"])) == {"ok", "available", "version", "notes", "error"}
    assert set(u.install(root=env["src"])) == {"ok", "message", "restart_needed"}
    assert set(u.rollback(root=env["src"])) == {"ok", "message", "restart_needed"}


# ------------------------------------------------------------ daily and health
def test_should_check_daily(env):
    assert u.should_check_daily() is False  # off by default
    (env["data"] / "settings.json").write_text(json.dumps({"updates": {"check_daily": True, "source": ""}}))
    assert u.should_check_daily() is True  # never checked
    u._save_state(env["data"], last_check=time.time())
    assert u.should_check_daily() is False
    assert u.should_check_daily(now=time.time() + u.DAILY_SECONDS + 1) is True
    assert u.should_check_daily(now=time.time() - 3600) is True  # clock went back


def test_record_start_offers_rollback_after_two_failures(env):
    release(env)
    assert do_install(env)["ok"]
    assert u.record_start(False, root=env["src"]) == {"pending": True, "failures": 1, "offer_rollback": False}
    assert u.record_start(False, root=env["src"]) == {"pending": True, "failures": 2, "offer_rollback": True}
    assert u.record_start(True, root=env["src"])["pending"] is False
    assert u.record_start(False, root=env["src"])["pending"] is False  # confirmed healthy


# ------------------------------------------------------------ build, keys, sign
def test_build_excludes_and_secret_scan(env):
    files = u.release_files(env["rel"])
    assert "newpkg/deep/c.py" in files and "run.sh" in files
    assert not [f for f in files if f.startswith((".venv", "__pycache__", "bench/results"))]
    write(env["rel"], "fakes.py", "KEY = 'sk-ant-" + "A" * 30 + "'\n")            # a test's fake is no leak
    u.build(env["feed"], env["rel"])
    token = "sk-" + "ant-api03-" + "Zq8vR2mXw7LpT4nYc9KbH3sJdF6gUe1A"
    write(env["rel"], "leak.py", f"KEY = '{token}'\n")
    with pytest.raises(u.UpdateError, match="leak.py"):
        u.build(env["feed"], env["rel"])
    (env["rel"] / "leak.py").unlink()
    write(env["rel"], "VERSION", "one\n")
    with pytest.raises(u.UpdateError):
        u.build(env["feed"], env["rel"])


def test_a_checkout_releases_only_what_git_tracks(tmp_path):
    """20 Dec: 752 MB of compiler leftovers, ignored by git, went into the disk image."""
    import subprocess
    for f in ("kept.py", "app/.build/junk.o"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x = 1\n")
    assert u.release_files(tmp_path) == ["app/.build/junk.o", "kept.py"]         # a plain folder: everything
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "kept.py"], cwd=tmp_path, check=True)
    assert u.release_files(tmp_path) == ["kept.py"]


def test_build_removes_stale_signature(env):
    release(env)
    assert (env["feed"] / u.SIGNATURE_NAME).exists()
    u.build(env["feed"], env["rel"], notes="again")
    assert not (env["feed"] / u.SIGNATURE_NAME).exists()


def test_sign_checks_archive(env):
    release(env)
    arc = env["feed"] / "nova-1.0.1.tar.gz"
    arc.write_bytes(arc.read_bytes() + b"x")
    with pytest.raises(u.UpdateError, match="does not match"):
        u.sign(env["feed"], env["key"], keys_file=env["keys"])


def test_keygen_file_is_private_and_outside_repo(env, capsys):
    key = env["key"]
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    body = json.loads(key.read_text())
    assert body["kind"] == u.KEY_KIND and len(base64.b64decode(body["seed"])) == 32
    with pytest.raises(u.UpdateError, match="already exists"):
        u.keygen(key, root=env["src"])
    with pytest.raises(u.UpdateError, match="outside the Nova folder"):
        u.keygen(env["src"] / "k.key", root=env["src"])
    os.chmod(key, 0o644)
    with pytest.raises(u.UpdateError, match="chmod 600"):
        u._read_signing_key(key)
    os.chmod(key, 0o600)
    # the private seed never appears in a message
    out = u.keygen(env["tmp"] / "k2" / "k.key", root=env["src"])
    seed = json.loads((env["tmp"] / "k2" / "k.key").read_text())["seed"]
    assert seed not in out["message"] and seed not in json.dumps(out)
    # a private key file is never part of a release
    assert u.secrets_in(key.read_text())


def test_cli_status_json(env, capsys, monkeypatch):
    monkeypatch.setattr(u, "ROOT", env["src"])
    assert u.main(["status", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["version"] == "1.0.0"


def test_settings_updates_group():
    from novakit import settings

    assert settings.DEFAULTS["updates"] == {"check_daily": False, "source": ""}
    assert settings._validate("updates.source", "") == ("", None)
    assert settings._validate("updates.source", " ~/Nova-updates ") == ("~/Nova-updates", None)
    assert settings._validate("updates.check_daily", "on") == (True, None)


def test_a_module_the_release_dropped_is_removed_and_rollback_brings_it_back(env):
    write(env["src"], "pkg/gone.py", "GONE = 1\n")            # in this copy, no longer in the release
    release(env)
    before = snapshot(env["src"])
    r = do_install(env)
    assert r["ok"]
    after = snapshot(env["src"])
    assert "pkg/gone.py" not in after
    assert after["keep.txt"] == before["keep.txt"]           # only Python modules are removed
    r = u.rollback(root=env["src"])
    assert r["ok"] and snapshot(env["src"]) == before


# ---------------------------------------------------------------------------- git
def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=Sam", "-c", "user.email=sam@example.com", *args], check=True,
                   capture_output=True)


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """(the repository, a clone of it at 1.0.0). What install.sh would build is written down, not built."""
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path / "data"))
    there, here = tmp_path / "there", tmp_path / "here"
    there.mkdir()
    git(there, "init", "-q", "-b", "main")
    (there / "VERSION").write_text("1.0.0\n")
    (there / "install.sh").write_text("echo built >> built.txt\n")
    git(there, "add", "-A")
    git(there, "commit", "-qm", "one")
    subprocess.run(["git", "clone", "-q", str(there), str(here)], check=True, capture_output=True)
    return there, here


def release_there(there, version="1.1.0", install="echo built >> built.txt\n"):
    (there / "VERSION").write_text(version + "\n")
    (there / "install.sh").write_text(install)
    git(there, "commit", "-qam", version)


def test_a_clone_updates_from_its_repository(clone):
    there, here = clone
    assert u.check(root=here) == {"ok": True, "available": False, "version": None, "notes": "", "error": ""}
    assert "up to date" in u.install(root=here)["message"] and not (here / "built.txt").exists()
    release_there(there)
    assert u.check(root=here)["version"] == "1.1.0" and (here / "VERSION").read_text() == "1.0.0\n"
    r = u.install(root=here)
    assert r["ok"] and r["restart_needed"] and "1.1.0" in r["message"]
    assert (here / "VERSION").read_text() == "1.1.0\n" and (here / "built.txt").read_text() == "built\n"
    assert u.status(root=here)["source"] == "git (origin/main)"


def test_a_clone_with_changes_in_the_way_is_left_alone(clone):
    there, here = clone
    release_there(there)
    (here / "VERSION").write_text("1.0.0 mine\n".replace(" mine", "\n"))
    r = u.install(root=here)
    assert not r["ok"] and "git could not do it" in r["message"] and not (here / "built.txt").exists()


def test_a_build_that_fails_is_said(clone):
    there, here = clone
    release_there(there, install="echo no compiler >&2; exit 1\n")
    r = u.install(root=here)
    assert not r["ok"] and "no compiler" in r["message"] and not r["restart_needed"]


def test_a_copy_from_the_disk_image_is_told_where_the_newest_is(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "VERSION").write_text("1.0.0\n")
    assert u.RELEASES in u.check(root=tmp_path)["error"] and u.RELEASES in u.install(root=tmp_path)["message"]
