"""What an app declares about itself decides what kind of app it is: made-up apps, no names, no live Mac state."""
import pytest

from novakit.safety import appkind, rules
from novakit.safety import rules_keys as Rkeys


def plist(category="", schemes=(), roles=()):
    return {"LSApplicationCategoryType": category,
            "CFBundleURLTypes": [{"CFBundleURLSchemes": list(schemes)}] if schemes else [],
            "CFBundleDocumentTypes": [{"CFBundleTypeRole": r} for r in roles]}


APPS = {   # bundle id -> Info.plist, apps nobody could have listed
    "zz.hexo.Hexo": plist("public.app-category.developer-tools", ["hexo"], ["Editor", "Shell"]),
    "zz.fleet.Fleet": plist("", ["http", "https", "file"], ["Viewer"]),
    "zz.pigeon.Pigeon": plist("public.app-category.productivity", ["mailto"], ["Editor", "Viewer"]),
    "zz.chirp.Chirp": plist("public.app-category.social-networking", ["chirp"]),
    "zz.ringo.Ringo": plist("public.app-category.business", ["sip", "tel"]),
    "zz.grid.Grid": plist("public.app-category.productivity", [], ["Editor", "Viewer"]),
    "zz.knobs.Knobs": plist("public.app-category.utilities", ["x-apple.knobs"], ["Editor"]),
    "zz.portal.Portal": plist("", ["rdp"], []),
    "zz.remote.Peek": plist("", ["vnc"], []),
    "zz.plain.Plain": plist("", [], []),
}


@pytest.fixture(autouse=True)
def fake_bundles():
    reads = []

    def read(bundle_id):
        reads.append(bundle_id)
        return APPS.get(bundle_id)

    appkind.set_reader(read)
    yield reads
    appkind.set_reader(lambda bundle_id: None)


def ctx(bundle, **extra):
    return {"front_app": "whatever it is called", "front_bundle": bundle, **extra}


def test_each_app_is_read_once_and_kept(fake_bundles):
    for _ in range(5):
        appkind.terminal(ctx("zz.hexo.Hexo"))
        appkind.browser(ctx("zz.hexo.Hexo"))
    assert fake_bundles == ["zz.hexo.Hexo"]
    appkind.forget()
    appkind.terminal(ctx("zz.hexo.Hexo"))
    assert fake_bundles == ["zz.hexo.Hexo"] * 2


def test_an_unknown_or_unreadable_bundle_is_nothing_special():
    for bundle in ("zz.missing.App", "", None, "zz.plain.Plain"):
        c = ctx(bundle)
        assert not any(f(c) for f in (appkind.terminal, appkind.browser, appkind.mail, appkind.messaging,
                                      appkind.documents, appkind.settings, appkind.remote))
    assert Rkeys.platform_of(ctx("zz.missing.App")) == "macos"


def test_what_the_app_declares_says_what_it_is():
    assert appkind.terminal(ctx("zz.hexo.Hexo")) and not appkind.documents(ctx("zz.hexo.Hexo"))     # a shell, not a text editor
    assert appkind.browser(ctx("zz.fleet.Fleet")) and not appkind.terminal(ctx("zz.fleet.Fleet"))
    assert appkind.mail(ctx("zz.pigeon.Pigeon")) and not appkind.documents(ctx("zz.pigeon.Pigeon"))
    assert appkind.messaging(ctx("zz.chirp.Chirp")) and appkind.messaging(ctx("zz.ringo.Ringo"))
    assert appkind.documents(ctx("zz.grid.Grid")) and not appkind.messaging(ctx("zz.grid.Grid"))
    assert appkind.settings(ctx("zz.knobs.Knobs")) and not appkind.settings(ctx("zz.grid.Grid"))
    assert appkind.remote(ctx("zz.portal.Portal")) and appkind.remote(ctx("zz.remote.Peek"))
    assert Rkeys.platform_of(ctx("zz.portal.Portal")) == "windows"


def test_a_step_inside_a_web_page_is_a_browser_step_whatever_the_front_app_is():
    assert appkind.browser({"front_app": "x", "web": True})
    assert not appkind.browser({"front_app": "x"})


@pytest.mark.parametrize("text, at", [
    ("user@host ~/code % ", True), ("maya@laptop:~/work$ ", True), ("~/code on main \u276f ", True),
    ("PS C:\\Users\\sam> ", True), ("# ", True), ("\u276f", True), ("last login\n\n  sam@mini  ~  % \n\n", True),
    ("Compiling 12 files...", False), ("Enter your name: ", False), ("Proceed? [Y/n]", False),
    ("-- INSERT --", False), ("   1  def run():\n   2      pass", False), ("", False),
])
def test_a_shell_prompt_is_a_shape_not_a_word(text, at):
    assert appkind.at_prompt(text) is at


def test_a_text_area_ending_in_a_prompt_makes_an_unknown_app_a_terminal_unless_it_edits_documents_or_browses():
    prompt = {"role": "AXTextArea", "at_prompt": True}
    assert appkind.terminal(ctx("zz.plain.Plain", focused=prompt))
    assert not appkind.terminal(ctx("zz.plain.Plain", focused={"role": "AXTextArea", "at_prompt": False}))
    assert not appkind.terminal(ctx("zz.plain.Plain", focused={"role": "AXTextField", "at_prompt": True}))
    assert not appkind.terminal(ctx("zz.grid.Grid", focused=prompt))
    assert not appkind.terminal(ctx("zz.fleet.Fleet", focused=prompt))


def test_return_means_what_the_app_is_not_what_it_is_called():
    """The same Return in a text area: it sends in a messaging app, runs in a terminal and is a new line in an app that
    edits documents, for apps with names no list holds."""
    box = {"role": "AXTextArea", "title": "..."}
    run = lambda bundle, **kw: rules.check_action("key", {"text": "Return"}, ctx(bundle, focused=box, secure_input=False, **kw))
    assert run("zz.chirp.Chirp")["verdict"] == "ask"
    assert run("zz.hexo.Hexo")["verdict"] == "ask"
    assert run("zz.grid.Grid")["verdict"] == "allow"
    assert run("zz.plain.Plain")["verdict"] == "allow"
    for name in ("Messages", "WhatsApp", "\u5fae\u4fe1", "\u062a\u0644\u063a\u0631\u0627\u0645", "\u041f\u043e\u0447\u0442\u0430"):
        assert rules.check_action("key", {"text": "Return"}, {"front_app": name, "focused": box, "secure_input": False})[
            "verdict"] == "allow"                        # a name alone tells the rules nothing
