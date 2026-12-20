"""First-run setup: the flow, when it shows, key-check error mapping, downloads (resume and verify), the voice
choice, and the window API in sample mode and with fakes. Pure: no network, no Keychain, no microphone."""
import hashlib
import json
import re
import sqlite3
import threading
import urllib.request
from urllib.parse import parse_qs, urlsplit

import pytest

from novakit.voice.listen import downloads as md
from novakit.setup import flow as sf
from novakit.setup import models as models_mod
from novakit.brain.providers import keydoctor as kd

F = {"consent": False, "provider": "anthropic", "demo": False, "needs_download": False}


def facts(**kw):
    return {**F, **kw}


# ------------------------------------------------------------------------------------------------ flow
def test_steps_in_order_and_conditional():
    f = sf.Flow()
    assert f.visible(facts()) == ["name", "provider", "key", "model", "connections", "permissions", "voice", "ready"]
    assert f.visible(facts(needs_download=True))[1] == "download"
    demo = f.visible(facts(demo=True))
    assert not {"key", "model", "connections"} & set(demo)


def test_provider_needs_a_pick_and_model_is_the_gate():
    f = sf.Flow("provider")
    assert not f.can_continue(facts(provider=""))
    assert f.next(facts()) and f.step == "key"
    assert f.next(facts()) and f.step == "model" and f.to_dict(facts())["gate"]
    assert not f.next(facts())                             # no yes, no way on
    assert f.next(facts(consent=True)) and f.step == "connections" and f.can_skip()


def test_skip_and_back_and_finish():
    f = sf.Flow("key")
    assert f.can_skip() and f.skip(facts()) and f.step == "model"     # skipping the key lands on the gate
    assert not sf.Flow("model").can_skip()
    assert f.back(facts()) and f.step == "key"
    d = sf.Flow("ready", seen=sf.STEPS)
    assert not d.next(facts())                                        # never finished without a yes
    assert d.next(facts(consent=True)) and d.finished
    assert sf.Flow("ready").next(facts(demo=True))                    # the Demo model sends nothing


def test_go_only_to_seen_steps_and_not_past_the_gate():
    f = sf.Flow("model", seen=["name", "provider", "key", "model", "permissions"])
    assert not f.go("permissions", facts())               # seen, but past the gate without consent
    assert f.go("permissions", facts(consent=True))
    assert not f.go("ready", facts(consent=True))         # never seen
    assert f.go("provider", facts()) and f.step == "provider"


def test_resume():
    r = sf.Flow.resume("ready", ["name"], facts())
    assert r.step == "model"                              # consent missing: back to the gate
    r = sf.Flow.resume("download", [], facts())
    assert r.step == "name"                               # nothing left to download
    assert sf.Flow.resume("voiceid", ["welcome"], facts()).step == "name"        # a step of an older Nova
    assert sf.Flow.resume("permissions", [], facts(consent=True)).to_dict(facts(consent=True))["position"] == "Step 6 of 8"


# ------------------------------------------------------------------------------------- when it shows
def _db(path, user_message: bool):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id INT, ts REAL, role TEXT, text TEXT)")
    if user_message:
        con.execute("INSERT INTO messages (session_id, ts, role, text) VALUES (1, 0, 'user', 'hi')")
    con.commit()
    con.close()


def test_needs_setup_for_a_new_mac_even_after_nova_started(tmp_path):
    assert sf.needs_setup(tmp_path, env={})
    (tmp_path / "settings.json").write_text("{}")         # Nova's first start writes these
    _db(tmp_path / "nova.db", user_message=False)
    assert sf.needs_setup(tmp_path, env={})
    assert not (tmp_path / "onboarding.json").exists()


def test_used_before_counts_as_set_up_and_is_recorded(tmp_path):
    _db(tmp_path / "nova.db", user_message=True)
    assert not sf.needs_setup(tmp_path, env={})
    assert json.loads((tmp_path / "onboarding.json").read_text())["migrated"] is True
    t2 = tmp_path / "b"
    (t2 / "voice").mkdir(parents=True)
    (t2 / "voice" / "anchor.npy").write_bytes(b"x")
    assert not sf.needs_setup(t2, env={})


def test_needs_setup_started_finished_forced_and_off(tmp_path):
    st = sf.SetupStore(tmp_path / "onboarding.json")
    st.update(step="key")
    assert sf.needs_setup(tmp_path, env={})
    st.update(finished=True)
    assert not sf.needs_setup(tmp_path, env={})
    assert sf.needs_setup(tmp_path, env={"NOVA_FORCE_SETUP": "1"})
    assert not sf.needs_setup(tmp_path / "new", env={}, show_on_first_run=False)
    assert (tmp_path / "onboarding.json").stat().st_mode & 0o777 == 0o600


def test_brain_model_from_settings(tmp_path):
    from novakit.settings import Settings
    p = tmp_path / "settings.json"
    s = Settings(p)
    assert sf.brain_model("claude-opus-5-5", False, p) == "claude-haiku-5-5"     # the default the status line names
    s.update({"provider.model": "claude-haiku-5-5"})
    assert sf.brain_model("claude-opus-5-5", False, p) == "claude-haiku-5-5"
    assert sf.brain_model("claude-opus-5-5", True, p) == "claude-opus-5-5"         # --model wins
    s.update({"provider.name": "openai", "provider.model": "gpt-6-luna"})
    assert sf.brain_model("claude-opus-5-5", False, p) == "claude-opus-5-5"


# ------------------------------------------------------------------------------- key checks, mapping
@pytest.mark.parametrize("status,text,vendor,code", [
    (200, "{}", "openai", kd.OK),
    (401, '{"error":{"message":"Incorrect API key provided"}}', "openai", kd.BAD_KEY),
    (403, '{"error":{"code":"unsupported_country_region_territory","message":"Country, region, or territory not supported"}}', "openai", kd.REGION),
    (429, '{"error":{"code":"insufficient_quota","message":"You exceeded your current quota"}}', "openai", kd.NO_CREDIT),
    (429, '{"error":{"message":"Rate limit reached for requests"}}', "openai", kd.RATE_LIMIT),
    (400, '{"error":{"message":"Your credit balance is too low to access the Anthropic API."}}', "anthropic", kd.NO_CREDIT),
    (400, '{"error":{"status":"INVALID_ARGUMENT","message":"API key not valid. Please pass a valid API key.","details":[{"reason":"API_KEY_INVALID"}]}}', "gemini", kd.BAD_KEY),
    (400, '{"error":{"status":"FAILED_PRECONDITION","message":"User location is not supported for the API use."}}', "gemini", kd.REGION),
    (403, '{"error":{"message":"The Gemini API free tier is not available for this project. Please set up billing"}}', "gemini", kd.NO_CREDIT),
    (402, '{"error":{"status":"payment_required"}}', "gemini", kd.NO_CREDIT),
    (403, '{"error":{"message":"Permission denied for model"}}', "openai", kd.NO_ACCESS),
    (503, "overloaded", "openai", kd.DOWN),
    (None, "", "openai", kd.OFFLINE),
])
def test_classify(status, text, vendor, code):
    assert kd.classify(status, text, vendor) == code


KEY = "sk-ant-api03-" + "x" * 40


def _never_echoes(d):
    blob = json.dumps(d.to_dict())
    assert KEY not in blob and "x" * 20 not in blob


def test_diagnose_reads_balances_from_free_checks():
    d = kd.diagnose("openrouter", "sk-or-v1-" + "a" * 30, get=lambda u, h: (200, '{"data":{"limit_remaining":0}}'))
    assert d.code == kd.NO_CREDIT and d.mood == "red" and "openrouter.ai/settings/credits" in d.fix_url
    d = kd.diagnose("elevenlabs", "sk_" + "c" * 30, get=lambda u, h: (200, '{"character_count":10000,"character_limit":10000}'))
    assert d.code == kd.NO_CREDIT
    d = kd.diagnose("openai", "sk-proj-" + "d" * 30, get=lambda u, h: (200, '{"data":[{"id":"gpt-6-luna"},{"id":"whisper-1"}]}'))
    assert d.ok and d.models == ["gpt-6-luna"] and d.mood == "ok"


def test_diagnose_sends_the_key_only_in_the_header_and_never_echoes_it():
    seen = {}

    def get(url, headers):
        seen["url"], seen["h"] = url, headers
        return 401, f'{{"error":"invalid x-api-key {KEY}"}}'
    d = kd.diagnose("anthropic", KEY, get=get)
    assert d.code == kd.BAD_KEY and seen["h"]["x-api-key"] == KEY and KEY not in seen["url"]
    _never_echoes(d)
    assert "Copy the key again" in d.fix and d.fix_label == "Open Anthropic keys"


def test_wrong_company_key_is_named():
    d = kd.diagnose("openai", KEY, get=lambda u, h: (401, "Incorrect API key"))
    assert "Anthropic key" in d.detail


def test_probe_finds_billing_and_ignores_a_renamed_model():
    get = lambda u, h: (200, '{"models":[]}')                                          # noqa: E731
    d = kd.diagnose("gemini", "AIza" + "e" * 35, probe=True, get=get,
                    post=lambda u, h, b: (403, "The Gemini API free tier is not available for this project. set up billing"))
    assert d.code == kd.NO_CREDIT and d.title == "No credit or billing"
    d = kd.diagnose("openai", "sk-proj-" + "f" * 30, probe=True, get=lambda u, h: (200, "{}"),
                    post=lambda u, h, b: (404, "model not found"))
    assert d.ok
    calls = []
    kd.diagnose("openai", "sk-proj-" + "f" * 30, probe=False, get=lambda u, h: (200, "{}"),
                post=lambda *a: calls.append(a))
    assert calls == []


def test_empty_unknown_and_sample():
    assert kd.diagnose("openai", "  ").code == kd.BAD_KEY
    assert kd.diagnose("nobody", "k").note == "no_check"
    assert kd.sample("openai", "sk-has-credit-problem").code == kd.NO_CREDIT
    assert kd.sample("openai", "sk-region").code == kd.REGION
    assert kd.sample("openai", "sk-limit").code == kd.RATE_LIMIT
    assert kd.sample("openai", "sk-good").ok


def test_from_exception():
    class E(Exception):
        status_code = 429
    assert kd.from_exception("openai", E("insufficient_quota")).code == kd.NO_CREDIT
    assert kd.from_exception("gemini", ConnectionError("closed by the server: please set up billing")).code == kd.NO_CREDIT
    assert kd.from_exception("openai", ValueError("bad json")) is None


# ------------------------------------------------------------------------------------------ downloads
# In-memory fakes for the transport (resolver + connection). Over a real local server with parallel pieces,
# drops, 503s and expired addresses: tests/test_downloads.py.
DATA = b"nova-model-bytes-" * 4000


def _file(data=DATA):
    return md.File("m.bin", "https://example.invalid/m.bin", len(data), hashlib.sha256(data).hexdigest())


class _Resp:
    def __init__(self, status, body, start):
        self.status, self._body, self._start = status, body, start

    def getheader(self, name, default=None):
        return f"bytes {self._start}-" if name == "Content-Range" and self.status == 206 else default

    def read(self, n):
        out, self._body = self._body[:n], self._body[n:]
        return out


def _transport(data=DATA, ignore_range=False, calls=None):
    """(resolver, conn_factory) serving data from memory."""
    class C:
        reused = False

        def get(self, url, start=0, end=None):
            if calls is not None:
                calls.append(start)
            ranged = end is not None and not ignore_range
            return _Resp(206 if ranged else 200, data[start:end + 1] if ranged else data, start)

        def close(self):
            pass
    return (lambda url: md.Source(url, len(data), not ignore_range)), C


def _fetch(tmp_path, f=None, **kw):
    resolver, conn = _transport(**{k: kw.pop(k) for k in list(kw) if k in ("data", "ignore_range", "calls")})
    return md.fetch_file(f or _file(), tmp_path, resolver=resolver, conn_factory=conn, **kw)


def test_fetch_verify_and_install(tmp_path):
    got = []
    p = _fetch(tmp_path, on_bytes=got.append)
    assert p.read_bytes() == DATA and sum(got) == len(DATA) and not (tmp_path / "m.bin.part").exists()
    assert not (tmp_path / "m.bin.part.json").exists()
    assert md.fetch_file(_file(), tmp_path, resolver=lambda *a: pytest.fail("no second download")) == p


def test_resume_asks_only_for_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(md, "PIECE", 10000)
    monkeypatch.setattr(md, "CHUNK", 1000)
    ev, calls = threading.Event(), []
    seen = []

    def stop_after(n):
        seen.append(n)
        if sum(seen) >= 25000:
            ev.set()
    with pytest.raises(md.DownloadError, match="paused"):
        _fetch(tmp_path, calls=calls, cancel=ev, on_bytes=stop_after, connections=1)
    side = json.loads((tmp_path / "m.bin.part.json").read_text())
    assert side["done"] == [[0, 25000]] and sum(seen) == 25000           # the half piece is kept too
    calls.clear()
    _fetch(tmp_path, calls=calls)
    assert calls[0] == 25000 and (tmp_path / "m.bin").read_bytes() == DATA


def test_server_ignoring_range_starts_again(tmp_path, monkeypatch):
    monkeypatch.setattr(md, "PIECE", 4096)
    (tmp_path / "m.bin.part").write_bytes(DATA[:5000])                    # the older front-to-back kind
    got = []
    _fetch(tmp_path, ignore_range=True, on_bytes=got.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA and sum(got) == len(DATA) - 4096


def test_checksum_mismatch_is_thrown_away(tmp_path):
    bad = md.File("m.bin", "u", len(DATA), "0" * 64)
    with pytest.raises(md.DownloadError, match="checksum"):
        _fetch(tmp_path, f=bad)
    assert not (tmp_path / "m.bin").exists() and not (tmp_path / "m.bin.part").exists()
    assert not (tmp_path / "m.bin.part.json").exists()


def test_cancel_keeps_the_part(tmp_path):
    ev = threading.Event()
    ev.set()
    with pytest.raises(md.DownloadError, match="paused"):
        _fetch(tmp_path, cancel=ev)


def test_job_disk_check_and_plan(tmp_path):
    item = md.Item("x", "X", "", tmp_path / "x", [_file()])
    assert not item.installed() and item.view()["size"] == "68 KB"
    assert not md.disk_check([item], free=lambda p: 100)["ok"]
    assert "Free some space" in md.disk_check([item], free=lambda p: 100)["message"]
    assert md.disk_check([item], free=lambda p: 10**9)["ok"]
    resolver, conn = _transport()
    job = md.Job([item], resolver=resolver, conn_factory=conn)
    job.run()
    assert job.state == "done" and item.installed() and job.progress()["fraction"] == 1.0
    assert [i.id for i in md.plan()] == ["speech:fluid-pro", "voice:pocket-tts", "decider:d1", "voiceid"]


def test_voice_pins_match_what_nova_loads(tmp_path):
    from novakit.voice.speak import pocket
    v = md.voice_item(tmp_path)
    assert {f.name for f in v.files} == set(pocket.FILES) and v.size == sum(f[3] for f in pocket.FILES.values())
    assert all(re.search(r"/resolve/[0-9a-f]{40}/", f.url) and len(f.sha256) == 64 for f in v.files)
    assert {f"{name}.safetensors" for name in pocket.VOICES} < set(pocket.FILES)
    assert not pocket.installed(tmp_path) and not v.installed()


def test_decision_model_pins_and_where_nova_finds_it(tmp_path, monkeypatch):
    from novakit.brain.decide import d1, local
    from novakit.settings import decider
    it = md.decider_item(tmp_path)
    assert d1.REPO == decider.DEFAULT_MODEL and {f.name for f in it.files} == set(d1.FILES)
    assert all(re.search(r"/resolve/[0-9a-f]{40}/", f.url) and len(f.sha256) == 64 for f in it.files)
    monkeypatch.setattr(d1, "DIR", tmp_path)
    monkeypatch.setattr(d1, "FILES", {"config.json": (2, "x")})
    assert not d1.installed()
    (tmp_path / "config.json").write_text("{}")
    assert d1.installed() and local.local_model_path(d1.REPO) == str(tmp_path)


# -------------------------------------------------------------------------------------------- models
def test_provider_and_model_choices():
    assert models_mod.settings_patch({"provider": "anthropic"}) == {
        "provider.name": "anthropic", "provider.model": "claude-haiku-5-5", "provider.base_url": ""}
    ms = models_mod.model_choices("anthropic", ["claude-haiku-5-5", "claude-new-6"])
    assert ms[0] == {"id": "claude-haiku-5-5", "name": "Haiku 5.5", "tag": "Recommended", "recommended": True}
    assert models_mod.pretty_model("gpt-6-luna") == "GPT-6 Luna"
    assert models_mod.pretty_model("google/gemini-3.1-flash-lite") == "Gemini 3.1 Flash Lite"
    assert ms[-1]["id"] == "claude-new-6"


def test_live_socket_close_keeps_the_reason():
    from novakit.voice.live.base import WSTransport

    class WS:
        def recv_data(self):
            return 8, b"\x03\xf0The Gemini API free tier is not available for this project."
    t = WSTransport.__new__(WSTransport)
    t.ws, t._mod = WS(), __import__("websocket")
    with pytest.raises(ConnectionError, match="free tier"):
        t.recv()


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
    st, v = call(srv, "GET", "setup")
    assert st == 200 and v["step"] == "name" and v["sample"] and v["mascot"]["mood"] == "hello" and v["name"]["value"] == ""
    assert call(srv, "POST", "setup", {"action": "next", "name": "<script>"})[0] == 400
    _, v = call(srv, "POST", "setup", {"action": "next", "name": "  sam  "})
    assert srv.backend._prefs_store().get()["user"]["name"] == "Sam"                    # throwaway copy
    assert v["step"] == "download" and v["download"]["state"] == "idle" and v["download"]["need_text"] == "2.3 GB"
    assert [i["model"] for i in v["download"]["items"]] == ["Fluid Speech Pro", "Pocket TTS", "d1-2B", "Voice ID"]
    _, p = call(srv, "POST", "setup/download", {"do": "start"})
    assert p["state"] in ("running", "done")
    _, v = call(srv, "POST", "setup", {"action": "next"})                # goes on while it arrives
    assert v["step"] == "provider" and [p["id"] for p in v["providers"]] == ["openrouter", "anthropic", "openai", "gemini"]
    assert call(srv, "POST", "setup", {"action": "choose", "provider": "mistral"})[0] == 400
    call(srv, "POST", "setup", {"action": "choose", "provider": "anthropic"})
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "key" and "credit" in v["key"]["hint"] and not v["key"]["have"]
    _, d = call(srv, "POST", "setup/key", {"vendor": "anthropic", "key": "sk-ant-demo-credit"})
    assert d["code"] == "no_credit" and d["mascot"]["mood"] == "alarm" and d["fix_url"]
    _, d = call(srv, "POST", "setup/key", {"vendor": "anthropic", "key": "sk-ant-demo-fine"})
    assert d["ok"] and d["mascot"]["mood"] == "happy"
    saved = (srv.backend.setup().store().path).read_text()
    assert "sk-ant-demo" not in saved                                    # the key is never written there
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "model" and v["gate"] and v["model"]["tag"] == "Recommended"
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "model" and v["moved"] is False                  # Continue alone does not pass the gate
    _, v = call(srv, "POST", "setup", {"action": "agree"})
    assert v["step"] == "connections" and [g["via"] for g in v["connections"]["groups"]] == ["Codex", "Claude Code", "Opencode"]
    _, v = call(srv, "POST", "setup", {"action": "skip"})
    assert v["step"] == "permissions" and v["consent"] and len(v["permissions"]["cards"]) == 3
    assert "Input Monitoring" not in [c["name"] for c in v["permissions"]["cards"]]
    assert srv.backend._prefs_store().get()["provider"]["name"] == "anthropic"           # throwaway copy
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "voice"
    _, v = call(srv, "POST", "setup", {"action": "skip"})
    assert v["step"] == "ready" and [i["id"] for i in v["ready"]["items"]] == ["hearing", "speaking", "deciding", "thinking"]
    srv.backend.setup().job.state = "done"
    assert call(srv, "POST", "setup/ready", {})[1]["ok"]
    _, v = call(srv, "POST", "setup", {"action": "finish", "talk": True})
    assert v["finished"]
    _, v = call(srv, "GET", "setup")                                     # opened again: from the start, name kept
    assert v["step"] == "name" and v["name"]["value"] == "Sam" and v["can_continue"]
    assert call(srv, "POST", "setup", {"action": "explode"})[0] == 400


def test_models_and_their_check(srv):
    su = srv.backend.setup()
    su.store().update(step="model", seen=["name", "provider", "key", "model"],
                      choices={"provider": "openrouter", "model": "google/gemini-3.1-flash-lite"})
    _, v = call(srv, "GET", "setup")
    assert v["model"]["recommended"] and v["check"] == {}
    _, cat = call(srv, "POST", "setup/models", {"vendor": "openrouter"})
    assert cat["models"][0]["recommended"] and cat["models"][0]["id"] == cat["default"] == "google/gemini-3.1-flash-lite"
    assert all(m["tag"] in ("fast", "cheap", "smart", "") for m in cat["models"])
    assert "tokens" not in json.dumps(cat) and "context" not in json.dumps(cat)
    _, cat = call(srv, "POST", "setup/models", {"vendor": "anthropic"})
    assert cat["default"] == "claude-haiku-5-5" and len(cat["models"]) == 3
    assert call(srv, "POST", "setup/models", {"vendor": "nobody"})[0] == 400
    _, r = call(srv, "POST", "setup/model-check", {"model": "openai/gpt-6-luna", "vendor": "openrouter"})
    assert r["ok"] and r["mascot"]["mood"] == "happy"
    _, r = call(srv, "POST", "setup/model-check", {"model": "acme/bad-model", "vendor": "openrouter"})
    assert not r["ok"] and r["mood"] == "red" and r["mascot"]["mood"] == "alarm"
    _, v = call(srv, "POST", "setup", {"action": "choose", "model": "acme/bad-model"})
    assert v["check"]["code"] == "no_tools"
    _, r = call(srv, "POST", "setup/model-check", {"model": "openai/gpt-6-luna", "vendor": "openrouter", "save": "settings"})
    prov = srv.backend._prefs_store().get()["provider"]
    assert r["saved"] and prov["name"] == "openrouter" and prov["model"] == "openai/gpt-6-luna"
    assert call(srv, "POST", "setup/models", {})[1]["in_settings"] == "openai/gpt-6-luna"      # Settings: the one in use


def test_catalog_tags_and_recommended_fallback(tmp_path, monkeypatch):
    from novakit.brain.providers import catalog
    fake = catalog.Catalog("openrouter", [
        catalog.Model("acme/zeta-pro", "Acme: Zeta Pro", True, True, 0, False, 3.0, 12.0),
        catalog.Model("acme/zeta-mini", "Acme: Zeta Mini", True, True, 0, False, 0.2, 0.8),
        catalog.Model("acme/tiny", "Acme: Tiny", True, True, 0, False, 0.05, 0.1),
        catalog.Model("acme/no-tools", "Acme: No Tools", True, False, 0, False, 0.05, 0.1),
        catalog.Model("acme/blind", "Acme: Blind", False, True, 0, False, 0.05, 0.1)], 0.0, "test")
    assert [m.tag() for m in fake.models[:3]] == ["smart", "fast", "cheap"]
    b, su, _s, _p = _real(tmp_path, monkeypatch, None)
    su._catalog = lambda vendor: fake
    out = su.models_of("openrouter")
    assert [m["id"] for m in out["models"]] == ["acme/zeta-mini", "acme/tiny", "acme/zeta-pro"]   # works with Nova only
    assert out["default"] == "acme/zeta-mini" and out["models"][0]["maker"] == "Acme"         # the default is missing: fastest
    assert out["models"][0]["name"] == "Zeta Mini"
    assert catalog._openrouter({"id": "a/b", "name": "B", "architecture": {"input_modalities": ["text", "image"]},
                                "supported_parameters": ["tools"], "pricing": {"prompt": "0.0000002", "completion": "x"}}
                               ).price_in == 0.2


def _answer(*blocks):
    from types import SimpleNamespace as NS
    sent = {}

    def create(**kw):
        sent.update(kw)
        if isinstance(blocks[0], Exception):
            raise blocks[0]
        return NS(content=list(blocks))
    return NS(messages=NS(create=create)), sent


def test_a_model_is_tried_with_a_picture_and_a_tool(tmp_path, monkeypatch):
    from novakit.brain.providers import modelcheck as mc, wire
    c, sent = _answer(wire.tool_block("t", "report_number", {"number": "4827"}))
    assert mc.check("openai", "m", client=c)["ok"]
    assert sent["messages"][0]["content"][0]["type"] == "image" and "tool_choice" not in sent      # some refuse a forced tool
    assert mc.check("openai", "m", client=_answer(wire.tool_block("t", "report_number", {"number": "12"}))[0])["code"] == "no_eyes"
    r = mc.check("openai", "m", client=_answer(wire.Block(type="text", text="It says 4827."))[0])
    assert not r["ok"] and r["code"] == "no_tools" and r["mood"] == "red"
    r = mc.check("openrouter", "m", client=_answer(wire.ProviderError("HTTP 402: Insufficient credits", 402))[0])
    assert r["code"] == "no_credit" and "openrouter.ai/settings/credits" in r["fix_url"]
    r = mc.check("openai", "m", client=_answer(wire.ProviderError("HTTP 400: Image input is not enabled", 400))[0])
    assert r["code"] == "no_eyes"
    r = mc.check("openai", "m", client=_answer(wire.ProviderError(f"HTTP 400: bad model {KEY}", 400))[0])
    assert r["code"] == "no_model" and KEY not in json.dumps(r)
    b, su, _s, problems = _real(tmp_path, monkeypatch, None)
    su._checker = lambda vendor, model, base: mc.check(vendor, model, client=_answer(wire.Block(type="text", text="hi"))[0])
    r = su.check_model("acme/zeta-mini", "openrouter", "settings")
    assert not r["ok"] and problems[-1].mood == "red" and su.mascot["mood"] == "alarm"
    assert b._prefs_store().get()["provider"].get("model", "") != "acme/zeta-mini"           # not saved on failure


def test_more_providers(srv):
    su = srv.backend.setup()
    call(srv, "POST", "setup", {"action": "next"})                  # the name is optional
    call(srv, "POST", "setup", {"action": "skip"})
    _, v = call(srv, "GET", "setup")
    assert [p["id"] for p in v["more"]] == ["chatgpt", "openai-compatible"]
    call(srv, "POST", "setup", {"action": "choose", "provider": "chatgpt"})
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "key" and v["key"]["kind"] == "signin" and v["key"]["signed_in"]
    assert call(srv, "POST", "setup/signin", {})[1]["signed_in"]
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "model" and v["model"]["id"] == "default" and v["sends_to"] == "OpenAI"
    # any other server: its address is kept once it answered, its model is picked from its list
    su.store().update(step="provider")
    call(srv, "POST", "setup", {"action": "choose", "provider": "openai-compatible"})
    call(srv, "POST", "setup", {"action": "next"})
    assert call(srv, "POST", "setup/server", {"base_url": "not a url"})[0] == 400
    _, r = call(srv, "POST", "setup/server", {"base_url": "http://localhost:8000/v1", "key": "offline-abc12345"})
    assert not r["ok"] and "base_url" not in su.choices()
    _, r = call(srv, "POST", "setup/server", {"base_url": "http://localhost:8000/v1", "key": "abc12345"})
    assert r["ok"] and r["saved"] and "abc12345" not in su.store().path.read_text()
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "model" and v["model"] is None and v["on_this_mac"] and v["sends_to"] == "localhost:8000"
    _, got = call(srv, "POST", "setup/models", {"vendor": "openai-compatible"})
    assert [m["id"] for m in got["models"]] == ["sample-large", "sample-small"] and not got["default"]
    call(srv, "POST", "setup", {"action": "choose", "model": "sample-large"})
    _, v = call(srv, "POST", "setup", {"action": "agree"})
    prov = srv.backend._prefs_store().get()["provider"]
    assert v["step"] == "connections" and (prov["name"], prov["model"]) == ("openai-compatible", "sample-large")
    assert prov["base_url"] == "http://localhost:8000/v1"
    su.store().update(step="model", choices={"provider": "anthropic", "model": "claude-haiku-5-5"})
    call(srv, "POST", "setup", {"action": "agree"})
    assert not srv.backend._prefs_store().get()["provider"]["base_url"]          # it was the other server's address


def test_the_voice_page(srv):
    su = srv.backend.setup()
    su.store().update(step="voice", consent=True, choices={"provider": "anthropic", "model": "claude-haiku-5-5"})
    _, v = call(srv, "GET", "setup")
    assert v["step"] == "voice" and v["can_skip"] and v["voice"]["state"] == "off" and len(v["voice"]["sentences"]) >= 3
    assert call(srv, "POST", "setup/voice", {"do": "start"})[1]["state"] == "learning"
    su._lesson_at -= 60
    assert call(srv, "POST", "setup/voice", {"do": "status"})[1]["state"] == "learned"
    assert call(srv, "POST", "setup/voice", {"do": "explode"})[0] == 400
    _, v = call(srv, "POST", "setup", {"action": "next"})
    assert v["step"] == "ready" and su._lesson_at is None                          # leaving the page ends it


def test_the_voice_page_of_the_real_nova(tmp_path, monkeypatch):
    _b, su, _s, _p = _real(tmp_path, monkeypatch, None)
    assert "not running" in su.voice("start")["note"]
    asked = []
    su.nova = lambda cmd: asked.append(cmd) or {"ok": True, "state": "learning", "have": 1, "need": 3}
    got = su.voice("start")
    assert asked == [{"cmd": "voice_lesson", "do": "start"}] and got["mic"] and got["have"] == 1 and "report" not in got
    su.nova = lambda cmd: {"ok": True, "state": "failed", "fails": [{"score": 0.3, "needed": 0.45, "snr_db": 18}] * 2}
    q = parse_qs(urlsplit(su.voice("status")["report"]).query)   # opened by the user; Nova itself sends nothing
    assert "Voice ID" in q["title"][0] and "0.3" in q["body"][0] and "Sam" not in q["body"][0]


def test_another_server_in_real_mode(tmp_path, monkeypatch):
    seen = []

    def get(url, headers):
        seen.append((url, headers))
        return (200, '{"data":[{"id":"big"},{"id":"embed-1"}]}') if url.endswith("/v1/models") else (404, "nope")
    b, su, saved, _p = _real(tmp_path, monkeypatch, get)
    su._checker = lambda vendor, model, base: {"ok": True, "code": "ok", "mood": "ok", "title": f"{vendor} {model} {base}"}
    r = su.connect_server("http://localhost:9999", "k" * 12)            # /v1 was forgotten
    assert r["ok"] and r["base_url"] == "http://localhost:9999/v1" and r["models"] == ["big"]
    assert saved == {"openai-compatible": "k" * 12} and seen[0][1] == {"Authorization": "Bearer " + "k" * 12}
    assert su.check_model("big", "openai-compatible")["title"] == "openai-compatible big http://localhost:9999/v1"
    su._saved_key = lambda vendor: "old-key-of-the-first"
    su.connect_server("http://localhost:7777/v1")
    assert seen[-1][1] == {}                                            # the saved key is not sent to another address
    su.sender = lambda url, headers: (401, "")
    r = su.connect_server("http://localhost:7778/v1")
    assert r["title"] == "It wants a key" and not r["ok"]


def test_demo_and_reset(srv):
    call(srv, "POST", "setup", {"action": "next"})
    _, v = call(srv, "POST", "setup", {"action": "demo"})
    assert v["step"] == "permissions" and "key" not in [s["id"] for s in v["steps"]]
    _, v = call(srv, "POST", "setup", {"action": "reset"})
    assert v["step"] == "name"


def test_setup_page_is_served(srv):
    with urllib.request.urlopen(srv.url + "setup.html") as r:
        html = r.read().decode()
    assert "setup.js" in html and "su-mascot" in html


# ------------------------------------------------------------------------- real mode, with fakes only
def _real(tmp_path, monkeypatch, get):
    from novakit.settings import Settings
    from novakit.ui import backend, setup_api
    b = backend.Backend(None, None, None, Settings(tmp_path / "settings.json"), data_dir_path=tmp_path)
    monkeypatch.setattr(b, "permissions", lambda: {"permissions": [{"name": "Microphone", "ok": True}], "all_ok": False})
    saved, problems = {}, []
    su = setup_api.Setup(b, sender=get, keystore=(lambda v, k: saved.__setitem__(v, k) or True, lambda v: v in saved),
                         problem=lambda d: problems.append(d) or False, nova=lambda cmd: {"ok": False}, items=[])
    b._setup = su
    return b, su, saved, problems


def test_real_key_saved_only_when_it_works(tmp_path, monkeypatch):
    b, su, saved, problems = _real(tmp_path, monkeypatch, lambda u, h: (401, "invalid x-api-key"))
    su.store().update(step="key", choices={"provider": "anthropic"})
    b._prefs_store().update({"setup.key_probe": "off"})
    d = su.test_key("anthropic", KEY)
    assert d["code"] == "bad_key" and saved == {} and problems[-1].mood == "red"
    su.sender = lambda u, h: (200, '{"data":[{"id":"claude-haiku-5-5"}]}')
    d = su.test_key("anthropic", KEY)
    assert d["ok"] and d["saved"] and saved == {"anthropic": KEY} and problems[-1].mood == "ok"
    assert KEY not in (tmp_path / "onboarding.json").read_text()
    assert su.view()["key"]["have"]


def test_last_page_asks_the_running_nova(tmp_path, monkeypatch):
    b, su, _s, _p = _real(tmp_path, monkeypatch, None)
    assert not su.ready()["ok"] and "not running" in su.ready()["items"][0]["text"]
    asked = []
    got = {"ok": True, "hearing": True, "speaking": True, "deciding": True, "thinking": {"state": "error", "message": "No credit."}}
    su.nova = lambda cmd: asked.append(cmd) or got
    r = su.ready(ask=True)
    assert not r["ok"] and asked[-1] == {"cmd": "setup_check", "ask": True}
    assert r["items"][-1] == {"id": "thinking", "name": "Thinking", "state": "bad", "text": "No credit.", "step": "key"}
    got["thinking"] = {"state": "ok", "message": ""}
    assert su.ready()["ok"]
    monkeypatch.setattr(b, "permissions", lambda: {"permissions": [{"name": "Microphone", "ok": False}], "all_ok": False})
    assert su.ready()["items"][0]["step"] == "permissions" and not su.ready()["ok"]
    su.store().update(step="ready", consent=True, choices={"provider": "anthropic"})
    assert su.act({"action": "finish", "talk": True})["finished"] and asked[-1] == {"cmd": "first_talk"}
    assert not sf.needs_setup(tmp_path, env={})


def test_setup_settings_and_advanced_group():
    import tempfile

    from novakit.settings import Settings
    from novakit.ui import panels
    s = Settings(tempfile.mkdtemp() + "/s.json")
    assert s.get()["setup"] == {"show_on_first_run": True, "key_probe": True, "speak_problems": True, "sounds": True}
    assert s.update({"setup.sounds": "off"}).startswith("Changed")
    assert s.update({"setup.sounds": "maybe"}).startswith("Nothing changed")
    assert s.get()["agents"]["hermes"]["mode"] == "keep_updated"
    assert s.get()["downloads"] == {"connections": 8}
    assert s.update({"downloads.connections": "16"}).startswith("Changed")
    assert s.update({"downloads.connections": 17}).startswith("Nothing changed")
    assert s.update({"downloads.connections": 0}).startswith("Nothing changed")
    assert s.get()["downloads"]["connections"] == 16
    for k in ("live.provider", "provider.base_url", "speech.engine", "agents.hermes.mode", "setup.key_probe",
              "downloads.connections"):
        assert panels.group_of(k) == "advanced", k
    assert panels.group_of("provider.name") == "model"


def test_real_download_uses_the_connections_setting(tmp_path, monkeypatch):
    b, su, _s, _p = _real(tmp_path, monkeypatch, None)
    assert su._connections() == md.DEFAULT_CONNECTIONS
    b._prefs_store().update({"downloads.connections": "3"})
    assert su._connections() == 3
