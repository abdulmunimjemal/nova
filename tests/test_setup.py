"""First-run setup: the consent gate, when it shows, key checks, downloads, and the window API. Fakes only."""
import hashlib
import json
import sqlite3
import threading
import urllib.request

import pytest

from novakit.brain.providers import keydoctor as kd
from novakit.setup import flow as sf
from novakit.voice.listen import downloads as md
from novakit.voice.listen import downloads_net as DLnet
from novakit.voice.listen import downloads_plan as DLplan

KEY = "sk-ant-api03-" + "x" * 40


def facts(**kw):
    return {"consent": False, "provider": "anthropic", "demo": False, "needs_download": False, **kw}


def test_nothing_passes_the_model_gate_without_a_yes():
    f = sf.Flow("model", seen=["name", "provider", "model", "permissions"])
    assert not f.next(facts()) and not f.go("permissions", facts()) and not sf.Flow("model").can_skip()
    assert f.next(facts(consent=True)) and f.step == "permissions"
    assert not sf.Flow("ready", seen=sf.STEPS).next(facts())
    assert sf.Flow.resume("ready", ["name"], facts()).step == "model"          # resumed without consent: back to it
    f = sf.Flow("provider")
    assert not sf.Flow("provider").skip(facts(provider=""))                   # a provider first; its key can wait
    assert f.skip(facts()) and f.step == "model" and not f.skip(facts())      # no key yet: they can still agree


def test_a_provider_address_never_carries_over_to_another_provider():
    from novakit.setup import models
    now = {"name": "openai-compatible", "base_url": "http://localhost:7777/v1"}
    assert models.settings_patch({"provider": "openrouter"}, now) == {
        "provider.name": "openrouter", "provider.model": models.default_model("openrouter"), "provider.base_url": ""}
    assert models.settings_patch({"provider": "openai-compatible", "base_url": "http://localhost:9/v1", "model": "m"},
                                 now)["provider.base_url"] == "http://localhost:9/v1"


def test_the_brain_model_is_the_flag_or_the_one_picked(tmp_path):
    from novakit.settings import Settings
    path = tmp_path / "settings.json"
    Settings(path).update({"provider.name": "anthropic", "provider.model": "claude-sonnet-5-5"})
    assert sf.brain_model("claude-opus-5-5", False, path) == "claude-sonnet-5-5"
    assert sf.brain_model("claude-opus-5-5", True, path) == "claude-opus-5-5"            # a --model flag wins
    Settings(path).update({"provider.name": "openrouter"})
    assert sf.brain_model("claude-opus-5-5", False, path) == "claude-opus-5-5"           # not Anthropic: the flag's


def test_when_setup_shows(tmp_path):
    assert sf.needs_setup(tmp_path, env={})
    used = tmp_path / "used"
    used.mkdir()
    con = sqlite3.connect(used / "nova.db")
    con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id INT, ts REAL, role TEXT, text TEXT)")
    con.execute("INSERT INTO messages (session_id, ts, role, text) VALUES (1, 0, 'user', 'hi')")
    con.commit()
    con.close()
    assert not sf.needs_setup(used, env={})                                      # used before: set up
    st = sf.SetupStore(tmp_path / "onboarding.json")
    st.update(finished=True)
    assert not sf.needs_setup(tmp_path, env={}) and sf.needs_setup(tmp_path, env={"NOVA_FORCE_SETUP": "1"})
    assert (tmp_path / "onboarding.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("status,text,vendor,code", [
    (401, '{"error":{"message":"Incorrect API key provided"}}', "openai", kd.BAD_KEY),
    (403, '{"error":{"code":"unsupported_country_region_territory"}}', "openai", kd.REGION),
    (429, '{"error":{"code":"insufficient_quota"}}', "openai", kd.NO_CREDIT),
    (429, '{"error":{"message":"Rate limit reached for requests"}}', "openai", kd.RATE_LIMIT),
    (None, "", "openai", kd.OFFLINE),
])
def test_key_check_answers_are_read(status, text, vendor, code):
    assert kd.classify(status, text, vendor) == code


def test_the_key_goes_only_in_the_header_and_is_never_echoed():
    seen = {}

    def get(url, headers):
        seen["url"], seen["h"] = url, headers
        return 401, f'{{"error":"invalid x-api-key {KEY}"}}'
    d = kd.diagnose("anthropic", KEY, get=get)
    assert d.code == kd.BAD_KEY and seen["h"]["x-api-key"] == KEY and KEY not in seen["url"]
    assert KEY not in json.dumps(d.to_dict())


# ------------------------------------------------------------------------------------------ downloads
DATA = b"nova-model-bytes-" * 4000


class _Resp:
    def __init__(self, status, body, start):
        self.status, self._body, self._start = status, body, start

    def getheader(self, name, default=None):
        return f"bytes {self._start}-" if name == "Content-Range" and self.status == 206 else default

    def read(self, n):
        out, self._body = self._body[:n], self._body[n:]
        return out


def _fetch(tmp_path, sha=None, calls=None, **kw):
    class C:
        reused = False

        def get(self, url, start=0, end=None):
            if calls is not None:
                calls.append(start)
            return _Resp(206 if end is not None else 200, DATA[start:end + 1] if end is not None else DATA, start)

        def close(self):
            pass
    f = DLplan.File("m.bin", "https://example.invalid/m.bin", len(DATA), sha or hashlib.sha256(DATA).hexdigest())
    return md.fetch_file(f, tmp_path, resolver=lambda url: DLnet.Source(url, len(DATA), True), conn_factory=C, **kw)


def test_a_paused_download_resumes_with_only_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(DLplan, "PIECE", 10000)
    monkeypatch.setattr(DLplan, "CHUNK", 1000)
    ev, seen, calls = threading.Event(), [], []
    with pytest.raises(DLplan.DownloadError, match="paused"):
        _fetch(tmp_path, cancel=ev, connections=1, on_bytes=lambda n: seen.append(n) or (sum(seen) >= 25000 and ev.set()))
    _fetch(tmp_path, calls=calls)
    assert calls[0] == 25000 and (tmp_path / "m.bin").read_bytes() == DATA
    assert not (tmp_path / "m.bin.part").exists()


def test_a_wrong_checksum_is_thrown_away(tmp_path):
    with pytest.raises(DLplan.DownloadError, match="checksum"):
        _fetch(tmp_path, sha="0" * 64)
    assert not list(tmp_path.iterdir())


# ------------------------------------------------------------------------------------- window API
@pytest.fixture
def srv():
    from novakit.ui import server
    s = server.start_server(fake=True, write_files=False)
    yield s
    s.stop()


def call(srv, method, path, body=None):
    req = urllib.request.Request(srv.url + "api/" + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"X-Nova-Token": srv.token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_sample_walkthrough(srv):
    assert call(srv, "POST", "setup", {"action": "next", "name": "<script>"})[0] == 400
    call(srv, "POST", "setup", {"action": "next", "name": "sam"})
    call(srv, "POST", "setup/download", {"do": "start"})
    assert call(srv, "POST", "setup", {"action": "choose", "provider": "mistral"})[0] == 400
    call(srv, "POST", "setup", {"action": "choose", "provider": "anthropic"})
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "model"
    _, v = call(srv, "POST", "setup", {"action": "back"})
    assert v["step"] == "provider" and v["key"]["vendor"] == "anthropic"
    assert call(srv, "POST", "setup/key", {"vendor": "anthropic", "key": "sk-ant-demo-fine"})[1]["ok"]
    assert "sk-ant-demo" not in srv.backend.setup().store().path.read_text()
    call(srv, "POST", "setup", {"action": "next"})
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "model" and v["moved"] is False                  # Continue alone does not pass the gate
    assert call(srv, "POST", "setup", {"action": "agree"})[1]["step"] == "permissions"


# ------------------------------------------------------------------------- real mode, with fakes only
def _real(tmp_path, monkeypatch, get):
    from novakit.settings import Settings
    from novakit.ui import backend, setup_api
    b = backend.Backend(None, None, None, Settings(tmp_path / "settings.json"), data_dir_path=tmp_path)
    monkeypatch.setattr(b, "permissions", lambda: {"permissions": [{"name": "Microphone", "ok": True}], "all_ok": True})
    saved, problems = {}, []
    su = setup_api.Setup(b, sender=get, keystore=(lambda v, k: saved.__setitem__(v, k) or True, lambda v: v in saved),
                         problem=lambda d: problems.append(d) or False, nova=lambda cmd: {"ok": False}, items=[])
    b._setup = su
    return b, su, saved, problems


def test_a_key_is_saved_only_when_it_works(tmp_path, monkeypatch):
    b, su, saved, _ = _real(tmp_path, monkeypatch, lambda u, h: (401, "invalid x-api-key"))
    su.store().update(step="provider", choices={"provider": "anthropic"})
    b._prefs_store().update({"setup.key_probe": "off"})
    assert su.test_key("anthropic", KEY)["code"] == "bad_key" and saved == {}
    su.sender = lambda u, h: (200, '{"data":[{"id":"claude-haiku-5-5"}]}')
    assert su.test_key("anthropic", KEY)["saved"] and saved == {"anthropic": KEY}
    assert KEY not in (tmp_path / "onboarding.json").read_text()


def test_a_saved_key_is_never_sent_to_another_server(tmp_path, monkeypatch):
    seen = []
    _b, su, _s, _p = _real(tmp_path, monkeypatch, lambda url, h: seen.append(h) or (200, '{"data":[{"id":"big"}]}'))
    su._saved_key = lambda vendor: "old-key-of-the-first"
    su.connect_server("http://localhost:7777/v1")
    assert seen[-1] == {}


def test_a_model_check_reads_the_reply_and_a_failure_is_not_saved(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS

    from novakit.brain.providers import modelcheck as mc, wire

    def client(answer):
        def create(**kw):
            if isinstance(answer, Exception):
                raise answer
            return NS(content=[answer])
        return NS(messages=NS(create=create))
    assert mc.check("openai", "m", client=client(wire.tool_block("t", "report_number", {"number": "4827"})))["ok"]
    assert mc.check("openai", "m", client=client(wire.Block(type="text", text="It says 4827.")))["code"] == "no_tools"
    r = mc.check("openai", "m", client=client(wire.ProviderError(f"HTTP 400: bad model {KEY}", 400)))
    assert not r["ok"] and KEY not in json.dumps(r)
    b, su, _s, _p = _real(tmp_path, monkeypatch, None)
    su._checker = lambda vendor, model, base: mc.check(vendor, model, client=client(wire.Block(type="text", text="hi")))
    assert not su.check_model("acme/zeta-mini", "openrouter", "settings")["ok"]
    assert b._prefs_store().get()["provider"].get("model", "") != "acme/zeta-mini"


def test_finishing_ends_setup(tmp_path, monkeypatch):
    _b, su, _s, _p = _real(tmp_path, monkeypatch, None)
    su.nova = lambda cmd: {"ok": True, "hearing": True, "speaking": True, "deciding": True, "thinking": {"state": "ok"}}
    su.store().update(step="ready", consent=True, choices={"provider": "anthropic"})
    assert su.act({"action": "finish"})["finished"] and not sf.needs_setup(tmp_path, env={})


def test_a_step_saved_by_an_older_setup_resumes_where_it_is_now():
    for old, new in sf.MERGED.items():
        assert sf.Flow.resume(old, [old], facts(consent=True)).step == new
