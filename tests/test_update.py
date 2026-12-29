"""Updates: signing, every refusal, install and rollback. Temp folders only: the real Nova folder is never touched."""
import base64
import io
import json
import os
import stat
import subprocess
import tarfile
from pathlib import Path

import pytest

from novakit.setup import update as u
from novakit.setup import update_base as Ubase
from novakit.setup import update_apply as Uapply
from novakit.setup import update_release as Urelease
from novakit.setup import update_crypto as Ucrypto


def write(root: Path, rel: str, text: str, mode: int = 0o644) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.chmod(p, mode)


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("NOVA_DATA_DIR", str(data))
    src, rel = tmp_path / "src", tmp_path / "rel"
    for rel_path, old, new in (("VERSION", "1.0.0\n", "1.0.1\n"), ("nova.py", "old\n", "new\n"), ("a.py", "A = 1\n", "A = 2\n")):
        write(src, rel_path, old)
        write(rel, rel_path, new)
    write(src, "pkg/gone.py", "GONE = 1\n")                       # no longer in the release
    write(src, "keep.txt", "a local file of the user's\n")
    write(src, ".venv/bin/python", "not touched\n")
    write(rel, "newpkg/c.py", "C = 1\n")
    write(rel, "run.sh", "#!/bin/sh\n", 0o755)
    write(rel, ".venv/bin/python", "must not ship\n")
    k = u.keygen(tmp_path / "secret" / "nova-update.key", root=src)
    Urelease.add_public_key(k["public_key"], tmp_path / "update_keys.json")
    return {"tmp": tmp_path, "data": data, "src": src, "rel": rel, "key": tmp_path / "secret" / "nova-update.key",
            "keys": tmp_path / "update_keys.json", "feed": tmp_path / "feed"}


def release(env, version=None, min_version="") -> None:
    if version:
        write(env["rel"], "VERSION", version + "\n")
    u.build(env["feed"], env["rel"], notes="Faster replies.", min_version=min_version)
    u.sign(env["feed"], env["key"], keys_file=env["keys"])


def resign(env, manifest: dict) -> None:
    (env["feed"] / Ubase.MANIFEST_NAME).write_text(json.dumps(manifest))
    sig = Ucrypto.ed25519_sign(Urelease._read_signing_key(env["key"]), (env["feed"] / Ubase.MANIFEST_NAME).read_bytes())
    (env["feed"] / Ubase.SIGNATURE_NAME).write_text(base64.b64encode(sig).decode())


def do_check(env, keys=None, **kw):
    return u.check(root=env["src"], source=str(env["feed"]), keys_file=keys or env["keys"], **kw)


def do_install(env, keys=None):
    return u.install(root=env["src"], source=str(env["feed"]), keys_file=keys or env["keys"])


def test_ed25519_rfc8032_vector():
    sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pk = Ucrypto.ed25519_public(sk)
    sig = Ucrypto.ed25519_sign(sk, b"")
    assert sig.hex() == ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e3970"
                         "1cf9b46bd25bf5f0595bbe24655141438e7a100b")
    assert Ucrypto.ed25519_verify(pk, b"", sig) and not Ucrypto.ed25519_verify(pk, b"x", sig)
    s = int.from_bytes(sig[32:], "little") + Ucrypto._Q                    # s >= group order: malleable, refused
    assert not Ucrypto.ed25519_verify(pk, b"", sig[:32] + s.to_bytes(32, "little"))


def test_a_signed_release_is_offered(env):
    release(env)
    assert do_check(env) == {"ok": True, "available": True, "version": "1.0.1", "notes": "Faster replies.", "error": ""}


def refuse_tampered(env):
    m = json.loads((env["feed"] / Ubase.MANIFEST_NAME).read_text())
    (env["feed"] / Ubase.MANIFEST_NAME).write_text(json.dumps({**m, "notes": "changed after signing"}))


def refuse_other_key(env):
    other = env["tmp"] / "other.json"
    Urelease.add_public_key(base64.b64encode(Ucrypto.ed25519_public(b"\x07" * 32)).decode(), other)
    env["keys"] = other


@pytest.mark.parametrize("spoil", [
    refuse_tampered, refuse_other_key,
    lambda env: (env["feed"] / Ubase.SIGNATURE_NAME).unlink(),
    lambda env: env.update(keys=env["tmp"] / "none.json"),
    lambda env: resign(env, {**json.loads((env["feed"] / Ubase.MANIFEST_NAME).read_text()), "sha256": "0" * 64}),
    lambda env: resign(env, {**json.loads((env["feed"] / Ubase.MANIFEST_NAME).read_text()), "size": 10}),
])
def test_an_unverified_release_changes_nothing(env, spoil):
    release(env)
    spoil(env)
    before = snapshot(env["src"])
    r = do_install(env)
    assert not r["ok"] and not r["restart_needed"] and snapshot(env["src"]) == before


@pytest.mark.parametrize("version,min_version", [("0.9.0", ""), ("1.0.0", ""), ("1.0.1", "1.0.1")])
def test_never_a_downgrade_a_reinstall_or_a_skipped_step(env, version, min_version):
    release(env, version=version, min_version=min_version)
    before = snapshot(env["src"])
    assert not do_check(env)["available"] and not do_install(env)["ok"] and snapshot(env["src"]) == before


@pytest.mark.parametrize("bad", ["http://example.com/feed", "https://user:pw@example.com/feed", "relative/folder"])
def test_only_https_or_a_local_folder(env, bad):
    with pytest.raises(u.UpdateError):
        u.resolve_feed(bad, env["data"])


def make_tar(path: Path, members: list) -> None:
    with tarfile.open(path, "w:gz") as tf:
        for m in members:
            ti = tarfile.TarInfo(m["name"])
            ti.type = m.get("type", tarfile.REGTYPE)
            if ti.type == tarfile.REGTYPE:
                ti.size = len(m.get("data", b""))
                tf.addfile(ti, io.BytesIO(m.get("data", b"")))
            else:
                ti.linkname = m.get("link", "")
                tf.addfile(ti)


BASE = [{"name": "VERSION", "data": b"1.0.1\n"}, {"name": "nova.py", "data": b"x"}]


@pytest.mark.parametrize("member", [
    {"name": "../evil.py"}, {"name": "/etc/evil"}, {"name": "a/../../evil"}, {"name": ".venv/bin/python"},
    {"name": "link.py", "type": tarfile.SYMTYPE, "link": "/etc/passwd"},
    {"name": "hard.py", "type": tarfile.LNKTYPE, "link": "nova.py"},
    {"name": "fifo", "type": tarfile.FIFOTYPE},
    {"name": "VERSION", "data": b"1.0.1\n"},
])
def test_unsafe_archives_are_refused(tmp_path, member):
    make_tar(tmp_path / "bad.tar.gz", BASE + [member])
    with pytest.raises(u.UpdateError):
        u.scan_archive(tmp_path / "bad.tar.gz", "1.0.1")
    make_tar(tmp_path / "ok.tar.gz", BASE)
    with pytest.raises(u.UpdateError):
        u.scan_archive(tmp_path / "ok.tar.gz", "1.0.2")                    # not the signed version


def test_a_symlinked_folder_is_not_followed(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (env["src"] / "pkg2").symlink_to(outside)
    write(env["rel"], "pkg2/x.py", "X = 1\n")
    release(env)
    assert not do_install(env)["ok"] and not list(outside.iterdir())


def test_install_then_rollback_restores_every_file(env):
    release(env)
    before = snapshot(env["src"])
    r = do_install(env)
    after = snapshot(env["src"])
    assert r["ok"] and r["restart_needed"] and after["a.py"][0] == b"A = 2\n" and after["run.sh"][1] == 0o755
    assert after["keep.txt"] == before["keep.txt"] and after[".venv/bin/python"] == before[".venv/bin/python"]
    assert "pkg/gone.py" not in after
    assert u.rollback(root=env["src"])["ok"] and snapshot(env["src"]) == before
    assert not u.rollback(root=env["src"])["ok"]


def test_no_rollback_over_a_tree_changed_since(env):
    release(env)
    do_install(env)
    write(env["src"], "VERSION", "1.0.5\n")
    assert not u.rollback(root=env["src"])["ok"] and (env["src"] / "VERSION").read_text() == "1.0.5\n"


def test_a_failed_write_puts_everything_back(env, monkeypatch):
    release(env)
    before = snapshot(env["src"])
    real, n = Uapply._write_atomic, [0]

    def flaky(dest, src, mode):
        n[0] += 1
        if n[0] == 3:
            raise OSError(28, "No space left on device")
        return real(dest, src, mode)
    monkeypatch.setattr(Uapply, "_write_atomic", flaky)
    assert not do_install(env)["ok"]
    assert snapshot(env["src"]) == before


def test_errors_become_answers_not_crashes(env, monkeypatch):
    monkeypatch.setattr(u, "load_keys", lambda *a, **k: 1 / 0)
    assert do_check(env)["ok"] is False and do_install(env)["ok"] is False


def test_two_failed_starts_after_an_update_offer_rollback(env):
    release(env)
    do_install(env)
    assert not u.record_start(False, root=env["src"])["offer_rollback"]
    assert u.record_start(False, root=env["src"])["offer_rollback"]
    assert not u.record_start(True, root=env["src"])["pending"]


def test_a_release_never_ships_a_secret_or_a_stale_signature(env):
    write(env["rel"], "fakes.py", "KEY = 'sk-ant-" + "A" * 30 + "'\n")            # a test's fake is no leak
    release(env)
    u.build(env["feed"], env["rel"], notes="again")
    assert not (env["feed"] / Ubase.SIGNATURE_NAME).exists()
    write(env["rel"], "leak.py", "KEY = 'sk-" + "ant-api03-" + "Zq8vR2mXw7LpT4nYc9KbH3sJdF6gUe1A'\n")
    with pytest.raises(u.UpdateError, match="leak.py"):
        u.build(env["feed"], env["rel"])


def test_a_checkout_releases_only_what_git_tracks(tmp_path):
    for f in ("kept.py", "app/.build/junk.o"):
        write(tmp_path, f, "x = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "kept.py"], cwd=tmp_path, check=True)
    assert Urelease.release_files(tmp_path) == ["kept.py"]


def test_the_signing_key_stays_private(env):
    assert stat.S_IMODE(env["key"].stat().st_mode) == 0o600
    with pytest.raises(u.UpdateError):
        u.keygen(env["src"] / "k.key", root=env["src"])                           # never inside the Nova folder
    out = u.keygen(env["tmp"] / "k2" / "k.key", root=env["src"])
    assert json.loads((env["tmp"] / "k2" / "k.key").read_text())["seed"] not in json.dumps(out)
    os.chmod(env["key"], 0o644)
    with pytest.raises(u.UpdateError):
        Urelease._read_signing_key(env["key"])


# ---------------------------------------------------------------------------- git
def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=Sam", "-c", "user.email=sam@example.com", *args],
                   check=True, capture_output=True)


@pytest.fixture
def clone(tmp_path, monkeypatch):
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


def release_there(there, install="echo built >> built.txt\n"):
    (there / "VERSION").write_text("1.1.0\n")
    (there / "install.sh").write_text(install)
    git(there, "commit", "-qam", "1.1.0")


def test_a_clone_updates_from_its_repository(clone):
    there, here = clone
    assert not u.check(root=here)["available"]
    release_there(there)
    assert u.install(root=here)["ok"] and (here / "VERSION").read_text() == "1.1.0\n" and (here / "built.txt").exists()


def test_a_clone_with_local_changes_or_a_failing_build_is_said(clone):
    there, here = clone
    release_there(there, install="echo no compiler >&2; exit 1\n")
    (here / "VERSION").write_text("mine\n")
    assert not u.install(root=here)["ok"] and (here / "VERSION").read_text() == "mine\n"
    (here / "VERSION").write_text("1.0.0\n")
    r = u.install(root=here)
    assert not r["ok"] and "no compiler" in r["message"]
