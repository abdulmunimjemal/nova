"""keys.services: Nova reads an Anthropic key from another Keychain entry (a backup) where it is, never copying it."""
from types import SimpleNamespace

from novakit.brain.providers import keys
from novakit.settings import _validate

DUMP = '''keychain: "/x/login.keychain-db"
    "acct"<blob>="nova-anthropic:1-first"
    "svce"<blob>="Nova-backup"
keychain: "/x/login.keychain-db"
    "acct"<blob>="OPENAI_API_KEY"
    "svce"<blob>="Nova-backup"
keychain: "/x/login.keychain-db"
    "acct"<blob>="nova-anthropic:other"
    "svce"<blob>="Elsewhere"
'''


def fake_run(calls):
    def run(argv, **kw):
        calls.append(argv)
        if argv[1] == "dump-keychain":
            return SimpleNamespace(returncode=0, stdout=DUMP)
        svc, acct = argv[argv.index("-s") + 1], argv[argv.index("-a") + 1]
        if (svc, acct) == ("Nova-backup", "nova-anthropic:1-first"):
            return SimpleNamespace(returncode=0, stdout="sk-ant-test\n")
        return SimpleNamespace(returncode=44, stdout="")
    return run


def test_a_backup_entry_is_read_where_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "keychain_available", lambda: True)
    calls = []
    got = keys.anthropic_keys(key_dir=tmp_path, run=fake_run(calls), labels_path=tmp_path / "l.json",
                              services=("Nova", "Nova-backup"))
    assert got == [("Nova-backup/1-first", "sk-ant-test")]
    assert not any("add-generic-password" in " ".join(c) for c in calls)     # never copied
    assert keys.keychain_accounts("Nova-backup", "nova-anthropic:", run=fake_run([])) == ["nova-anthropic:1-first"]


def test_only_listed_services_are_read(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "keychain_available", lambda: True)
    assert keys.anthropic_keys(key_dir=tmp_path, run=fake_run([]), labels_path=tmp_path / "l.json") == []


def test_services_setting_is_checked():
    assert _validate("keys.services", "Nova,  Nova-backup") == ("Nova, Nova-backup", None)
    assert _validate("keys.services", "Nova; rm -rf")[1]


def test_thinking_display_only_where_the_model_takes_it():
    from novakit.brain import brain
    from types import SimpleNamespace
    b = brain.Brain.__new__(brain.Brain)
    b.args = SimpleNamespace(model="claude-haiku-5-5", effort="low", fast=False)
    b.history, b.system_blocks, b.tools, b.web_search_tool = [], lambda: [], lambda: [], lambda: None
    kw = b.request_kwargs()
    assert kw["thinking"] == {"type": "disabled"} and kw["betas"] == []      # provider.think off: fastest first word
    b.provider_think = lambda: True
    assert b.request_kwargs()["thinking"] == {"type": "adaptive"}
    b.args.model = "claude-opus-5-5"
    kw = b.request_kwargs()
    assert kw["thinking"]["display"] == "updates" and "thinking-display-updates-2026-08-18" in kw["betas"]
