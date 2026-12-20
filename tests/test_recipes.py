"""Recipes: record, match and replay repeated tasks against fake hands (mocks only, no real input)."""
import json

import pytest

from novakit.hands import axtable
from novakit.hands import webpage
from novakit.brain import recipes
from novakit.brain.recipes import Recipes, parse_line, parse_view


# ------------------------------------------------------------------ fake hands: a tiny web app
SIGNUP = {
    "https://app.example.com/signup": {"title": "Sign up", "els": [
        {"role": "link", "label": "Home"},
        {"role": "email field", "label": "Email"},
        {"role": "text field", "label": "Full name"},
        {"role": "button", "label": "Continue", "go": "https://app.example.com/signup/step/2"}]},
    "https://app.example.com/signup/step/2": {"title": "Plan", "els": [
        {"role": "radio", "label": "Free"}, {"role": "radio", "label": "Team"},
        {"role": "button", "label": "Finish", "go": "https://app.example.com/welcome"}]},
    "https://app.example.com/welcome": {"title": "Welcome", "els": [{"role": "link", "label": "Dashboard"}]},
}


class FakeHands:
    """see()/act() like FastHands, printing views with webpage.format_web. Ids change on every read."""

    def __init__(self, pages, url, n=100):
        self.pages, self.url, self.n = pages, url, n
        self.values, self.typed, self.clicked, self.acts, self.sees = {}, [], [], [], 0
        self.fail_with = None

    def _view(self):
        page, els, self.ids = self.pages[self.url], [], {}
        for k, e in enumerate(page["els"]):
            self.n += 1
            i = f"w{self.n}"
            self.ids[i] = k
            d = {"id": i, "role": e["role"], "label": e["label"], "view": True}
            if e.get("secret"):
                d["secret"] = True
            elif self.values.get((self.url, k)):
                d["value"] = self.values[(self.url, k)]
            els.append(d)
        return webpage.format_web({"url": self.url, "title": page["title"], "scroll": 0, "height": 1200,
                                     "view": 800, "elements": els, "text": page.get("text", "")})

    def see(self, app="", query="", max_items=90):
        self.sees += 1
        return self._view()

    def act(self, steps, app=""):
        self.acts.append(steps)
        if self.fail_with:
            return self.fail_with + "\n\nNow:\n" + self._view()
        log, page = [], self.pages[self.url]
        for s in steps:
            k = self.ids.get(s.get("id"))
            if s.get("id") and k is None:
                log.append(f"missing {s['id']}")
                break
            e = page["els"][k] if k is not None else {}
            if s["do"] == "click":
                self.clicked.append(e["label"])
                log.append(f"clicked {s['id']}")
                if e.get("go"):
                    self.url = e["go"]
                    break
            elif s["do"] == "type":
                self.values[(self.url, k)] = s["text"]
                self.typed.append((e.get("label"), s["text"]))
                log.append(f"typed into {s.get('id')}")
            elif s["do"] == "key":
                log.append(f"pressed {s['keys']}")
        return "Done: " + "; ".join(log) + "\n\nNow:\n" + self._view()


def find_id(view, label, role=None):
    for e in parse_view(view)["els"]:
        if e["label"] == label and (role is None or e["role"] == role):
            return e["id"]
    raise AssertionError(f"{label} not in view")


def record(store, hands, request, plan, app=""):
    """Runs `plan` (a list of act batches; each step names its element by label) the way the brain
    would, recording every step with the view its id came from."""
    rec = store.recorder(request)
    view = hands.see(app)
    for batch in plan:
        steps = []
        for st in batch:
            s = {k: v for k, v in st.items() if k != "on"}
            if st.get("on"):
                s["id"] = find_id(view, st["on"])
            rec.step(app, None, view, s)
            steps.append(s)
        res = hands.act(steps, app)
        assert res.startswith("Done:"), res
        view = res.split("\n\nNow:\n", 1)[1]
    return rec, view


SIGNUP_PLAN = [
    [{"do": "type", "on": "Email", "text": "jo@example.com"}, {"do": "type", "on": "Full name", "text": "Jo Smith"},
     {"do": "click", "on": "Continue"}],
    [{"do": "click", "on": "Team"}, {"do": "click", "on": "Finish"}],
]


@pytest.fixture
def store(tmp_path):
    return Recipes(tmp_path / "recipes.json", retry_wait=0)


def saved_signup(store):
    hands = FakeHands(SIGNUP, "https://app.example.com/signup")
    rec, final = record(store, hands, "Fill the signup form with jo@example.com and name Jo Smith", SIGNUP_PLAN)
    assert rec.finish(True, final)
    return store.all()[0]


# ------------------------------------------------------------------ parsing what fasthands prints
WEB_FIXTURE = webpage.format_web({
    "url": "https://mail.example.com/u/0/inbox?tab=1", "title": "Inbox | Mail", "scroll": 120, "height": 3400,
    "view": 900, "text": "Welcome back\nw99 button 'Not an element'",
    "elements": [
        {"id": "w1", "role": "link", "label": "Inbox (3)", "view": True},
        {"id": "w2", "role": "search field", "label": "Search mail", "value": "invoices", "focused": True, "view": True},
        {"id": "w3", "role": "password field", "label": "Password", "secret": True, "view": True},
        {"id": "w4", "role": "button", "label": "Don't send", "view": False},
        {"id": "w5", "role": "text field", "label": "", "value": "a 'quoted' value", "view": True},
        {"id": "w6", "role": "button", "label": "Archive", "disabled": True, "view": True},
    ]})


def test_web_fixture_is_what_fasthands_prints():
    lines = WEB_FIXTURE.splitlines()
    assert lines[0] == "Chrome page: Inbox | Mail | https://mail.example.com/u/0/inbox?tab=1 (scrolled 120 of 3400px)"
    assert lines[2] == "w2 search field 'Search mail' value='invoices' focused"
    assert lines[4] == "w4 button \"Don't send\" (off screen)"
    assert lines[5] == "w5 text field value=\"a 'quoted' value\""


def test_parse_web_view():
    v = parse_view(WEB_FIXTURE)
    assert v["ctx"] == {"kind": "web", "host": "mail.example.com", "path": "u/*/inbox"}
    by = {e["id"]: e for e in v["els"]}
    assert set(by) == {"w1", "w2", "w3", "w4", "w5", "w6"}        # page text is never parsed as elements
    assert (by["w2"]["role"], by["w2"]["label"], by["w2"]["focused"]) == ("search field", "Search mail", True)
    assert by["w3"]["secret"] and not by["w2"]["secret"]
    assert by["w4"]["label"] == "Don't send"
    assert (by["w5"]["role"], by["w5"]["label"]) == ("text field", "")
    assert by["w6"]["disabled"] and by["w6"]["label"] == "Archive"


def test_parse_ax_view():
    long = "A very long window control title that goes on and on beyond eighty characters in total length"
    text = axtable.format_ax(
        {"name": "Notes", "window_title": "All iCloud"},
        [{"id": "e1", "role": "AXButton", "title": "New Note"},
         {"id": "e2", "role": "AXTextField", "title": "Search", "value": "groceries"},
         {"id": "e3", "role": "AXButton", "title": "", "enabled": False},
         {"id": "e4", "role": "AXButton", "title": "Delete", "layer": "sheet"},
         {"id": "e5", "role": "AXStaticText", "title": long}],
        {"role": "AXTextField", "title": "Passcode", "secure": True})
    assert "Focused: TextField 'Passcode' (password field)" in text
    v = parse_view(text)
    assert v["ctx"] == {"kind": "ax", "app": "Notes"} and v["focus_secret"]
    by = {e["id"]: e for e in v["els"]}
    assert (by["e1"]["role"], by["e1"]["label"]) == ("Button", "New Note")
    assert (by["e2"]["role"], by["e2"]["label"]) == ("TextField", "Search")
    assert by["e3"]["label"] == "" and by["e3"]["disabled"]
    assert by["e4"]["label"] == "Delete"
    assert long.startswith(by["e5"]["label"]) and len(by["e5"]["label"]) > 60     # cut at 80 by format_ax
    assert parse_line("e7 Button 'OK' [dialog]")["label"] == "OK"
    assert parse_line("not an element") is None


# ------------------------------------------------------------------ record, match, replay
def test_record_saves_descriptors_not_ids(store):
    r = saved_signup(store)
    assert r["slots"] == ["s0", "s1"] and len(r["steps"]) == 5
    email = r["steps"][0]
    assert email["slot"] == "s0" and "text" not in email and "id" not in email
    assert email["target"] == {"role": "email field", "label": "Email", "nth": 0, "count": 1}
    assert [s["new_view"] for s in r["steps"]] == [True, False, False, True, False]
    assert r["steps"][3]["ctx"] == {"kind": "web", "host": "app.example.com", "path": "signup/step/*"}
    assert "jo@example.com" not in json.dumps(r["steps"])


def test_match_and_replay_with_new_values(store):
    saved_signup(store)
    got = store.match("fill the signup form with ann@test.org and name Ann Lee.")
    assert got
    recipe, slots = got
    assert slots == {"s0": "ann@test.org", "s1": "Ann Lee"}
    hands = FakeHands(SIGNUP, "https://app.example.com/signup", n=500)      # different ids than recorded
    ok, log = store.replay(recipe, slots, hands)
    assert ok, log
    assert hands.typed == [("Email", "ann@test.org"), ("Full name", "Ann Lee")]
    assert hands.clicked == ["Continue", "Team", "Finish"]
    assert len(hands.acts) == 2 and hands.sees == 1         # batched per view; the act result view is reused
    assert hands.url.endswith("/welcome") and "Now:\nChrome page: Welcome" in log
    after = store.all()[0]
    assert after["uses"] == 1 and after["fails"] == 0 and after["last_ok"] > 0


def test_no_slot_recipe_matches_the_same_words_only(store):
    pages = {"https://app.example.com/home": {"title": "Home", "els": [
        {"role": "link", "label": "Reports", "go": "https://app.example.com/reports"}]},
        "https://app.example.com/reports": {"title": "Reports", "els": [
            {"role": "tab", "label": "Quarterly"}, {"role": "button", "label": "Export"}]}}
    hands = FakeHands(pages, "https://app.example.com/home")
    rec, final = record(store, hands, "Open the quarterly reports", [[{"do": "click", "on": "Reports"}],
                                                                     [{"do": "click", "on": "Quarterly"}]])
    assert rec.finish(True, final)
    assert store.all()[0]["pattern"] == ""
    for same in ("open the quarterly reports", "Open the quarterly reports."):
        assert store.match(same), same
    for other in ("open the monthly reports", "export the quarterly reports", "open the quarterly reports in excel",
                  "quarterly reports open", "close the quarterly reports", ""):
        assert store.match(other) is None, other


def test_unrelated_requests_never_match_slot_recipe(store):
    saved_signup(store)
    for other in ("fill the login form with ann@test.org and name Ann", "open gmail", "fill the signup form",
                  "fill the signup form with ann@test.org", "jo@example.com and name Jo Smith",
                  "delete the signup form with ann@test.org and name Ann"):
        assert store.match(other) is None, other


def test_replay_stops_when_element_is_ambiguous(store):
    saved_signup(store)
    pages = json.loads(json.dumps(SIGNUP))
    pages["https://app.example.com/signup"]["els"].append({"role": "email field", "label": "Email"})
    hands = FakeHands(pages, "https://app.example.com/signup")
    recipe, slots = store.match("fill the signup form with a@b.co and name Al")
    ok, log = store.replay(recipe, slots, hands)
    assert not ok and hands.acts == [] and "could not find one clear email field 'Email'" in log
    assert hands.sees == 2                                    # one more look, then hand back


def test_replay_stops_on_the_wrong_page(store):
    saved_signup(store)
    hands = FakeHands(SIGNUP, "https://app.example.com/welcome")
    recipe, slots = store.match("fill the signup form with a@b.co and name Al")
    ok, log = store.replay(recipe, slots, hands)
    assert not ok and hands.acts == [] and "not where this step was recorded" in log


# ------------------------------------------------------------------ failures
def test_failure_demotes_then_disables(store):
    saved_signup(store)
    req = "fill the signup form with a@b.co and name Al"
    hands = FakeHands(SIGNUP, "https://app.example.com/signup")
    hands.fail_with = "Done: w3 shows 'a@' instead of what I typed; fix it before going on"
    ok, log = store.replay(*store.match(req), hands)
    assert not ok and "instead of what I typed" in log and len(hands.acts) == 1
    assert store.all()[0]["fails"] == 1
    assert store.match(req)                                   # demoted, still usable
    store.replay(*store.match(req), hands)
    assert store.all()[0]["fails"] == 2 and store.match(req) is None


def test_success_resets_failures(store, tmp_path):
    pages = {"https://x.test/a": {"title": "A", "els": [{"role": "button", "label": "One"},
                                                         {"role": "button", "label": "Two"}]}}
    hands = FakeHands(pages, "https://x.test/a")
    rec, final = record(store, hands, "press one and two", [[{"do": "click", "on": "One"}, {"do": "click", "on": "Two"}]])
    assert rec.finish(True, final)
    hands.fail_with = "Done: could not click w3"
    store.replay(*store.match("press one and two"), hands)
    assert store.match("please press one and two now") is None    # demoted: only the very same words
    hands.fail_with = None
    ok, _ = store.replay(*store.match("press one and two"), hands)
    assert ok and store.all()[0]["fails"] == 0


def test_user_taking_over_is_not_a_failure(store):
    saved_signup(store)
    hands = FakeHands(SIGNUP, "https://app.example.com/signup")
    hands.fail_with = "Stopped: Sam started using the mouse or keyboard, so I stopped. Do not continue"
    ok, _ = store.replay(*store.match("fill the signup form with a@b.co and name Al"), hands)
    assert not ok and store.all()[0]["fails"] == 0


def test_recorder_keeps_only_clean_successes(store):
    hands = FakeHands(SIGNUP, "https://app.example.com/signup")
    rec, final = record(store, hands, "fill the signup form with jo@example.com and name Jo Smith", SIGNUP_PLAN)
    assert not rec.finish(False, final)
    rec, final = record(store, FakeHands(SIGNUP, "https://app.example.com/signup"), "go on", [[{"do": "click", "on": "Continue"}]])
    assert not rec.finish(True, final)                        # one step is not worth a recipe
    rec = store.recorder("click there and there")
    rec.step("", None, "", {"do": "click_xy", "x": 10, "y": 20})
    rec.step("", None, WEB_FIXTURE, {"do": "click", "id": "w1"})
    assert not rec.finish(True) and "cannot be replayed" in rec.why
    rec = store.recorder("open inbox and archive")
    rec.step("", None, WEB_FIXTURE, {"do": "click", "id": "w42"})
    assert "not in the view" in rec.why
    assert store.all() == []


# ------------------------------------------------------------------ safety
LOGIN = {
    "https://bank.example.com/": {"title": "Bank", "els": [
        {"role": "link", "label": "Account", "go": "https://bank.example.com/login"}]},
    "https://bank.example.com/login": {"title": "Log in", "els": [
        {"role": "text field", "label": "Username"}, {"role": "password field", "label": "Password", "secret": True},
        {"role": "button", "label": "Continue"}]},
}


def test_password_is_never_stored_or_replayed(store, tmp_path):
    hands = FakeHands(LOGIN, "https://bank.example.com/")
    rec, final = record(store, hands, "open my bank account page as sam77", [
        [{"do": "click", "on": "Account"}],
        [{"do": "type", "on": "Username", "text": "sam77"}, {"do": "type", "on": "Password", "text": "hunter2"},
         {"do": "click", "on": "Continue"}]])
    assert rec.finish(True, final)
    assert "hunter2" not in (tmp_path / "recipes.json").read_text()
    r = store.all()[0]
    assert [s["do"] for s in r["steps"]] == ["click", "type"] and r["confirm"] == "the password field"
    hands2 = FakeHands(LOGIN, "https://bank.example.com/")
    ok, log = store.replay(*store.match("open my bank account page as sam9"), hands2)
    assert ok and hands2.typed == [("Username", "sam9")] and "ask the user" in log


def test_typing_into_a_focused_password_field_is_not_stored(store):
    ax_view = axtable.format_ax({"name": "Keychain", "window_title": ""}, [{"id": "e1", "role": "AXButton", "title": "Unlock"}],
                                  {"role": "AXTextField", "title": "", "secure": True})
    rec = store.recorder("unlock the keychain")
    rec.step("Keychain", None, ax_view, {"do": "click", "id": "e1"})
    rec.step("Keychain", None, ax_view, {"do": "type", "text": "s3cret"})
    assert rec.steps[1]["secret"] and "text" not in rec.steps[1]


SEND = {
    "https://mail.example.com/": {"title": "Mail", "els": [
        {"role": "button", "label": "Compose", "go": "https://mail.example.com/compose"}]},
    "https://mail.example.com/compose": {"title": "New message", "els": [
        {"role": "text field", "label": "To"}, {"role": "text box", "label": "Message body"},
        {"role": "button", "label": "Send"}]},
}


def test_risky_final_click_is_left_for_the_user(store):
    hands = FakeHands(SEND, "https://mail.example.com/")
    rec, final = record(store, hands, "send weekly update attached to sam@example.com", [
        [{"do": "click", "on": "Compose"}],
        [{"do": "type", "on": "To", "text": "sam@example.com"}, {"do": "type", "on": "Message body", "text": "weekly update attached"},
         {"do": "click", "on": "Send"}]])
    assert rec.finish(True, final)
    r = store.all()[0]
    assert len(r["steps"]) == 3 and r["confirm"] == "clicking 'Send'"
    hands2 = FakeHands(SEND, "https://mail.example.com/")
    ok, log = store.replay(*store.match("send see you at noon to kim@example.com"), hands2)
    assert ok and "Send" not in hands2.clicked and ("To", "kim@example.com") in hands2.typed
    assert ("Message body", "see you at noon") in hands2.typed
    assert "Not done yet: I stopped before clicking 'Send'; ask the user" in log


def test_typed_text_not_from_the_request_is_never_stored(store, tmp_path):
    """Routine privacy (Freefall routines.py): a recording that typed the model's own words is not saved."""
    hands = FakeHands(SEND, "https://mail.example.com/")
    rec, final = record(store, hands, "draft the weekly update for sam@example.com", [
        [{"do": "click", "on": "Compose"}],
        [{"do": "type", "on": "To", "text": "sam@example.com"},
         {"do": "type", "on": "Message body", "text": "Weekly update attached."}]])
    assert not rec.finish(True, final)
    assert store.all() == [] and not (tmp_path / "recipes.json").exists()


def test_stored_request_keeps_slots_not_values(store, tmp_path):
    saved_signup(store)
    text = (tmp_path / "recipes.json").read_text()
    assert "jo@example.com" not in text and "Jo Smith" not in text
    assert store.all()[0]["request"] == "Fill the signup form with {s0} and name {s1}"


def test_credential_requests_and_secret_labels_are_never_stored(store):
    pages = {"https://x.test/a": {"title": "A", "els": [{"role": "button", "label": "One"},
                                                         {"role": "button", "label": "Two"}]}}
    rec, final = record(store, FakeHands(pages, "https://x.test/a"), "press one and two for my pin",
                        [[{"do": "click", "on": "One"}, {"do": "click", "on": "Two"}]])
    assert not rec.finish(True, final)
    leaky = {"https://x.test/a": {"title": "A", "els": [
        {"role": "button", "label": "One"}, {"role": "button", "label": "token sk-ant-abcdefghijklmnop"}]}}
    rec, final = record(store, FakeHands(leaky, "https://x.test/a"), "press one and the token",
                        [[{"do": "click", "on": "One"}, {"do": "click", "on": "token sk-ant-abcdefghijklmnop"}]])
    assert not rec.finish(True, final)
    assert store.all() == []


def test_dialog_and_unclear_steps_hand_over_to_the_model(store):
    view = axtable.format_ax({"name": "Notes", "window_title": "Notes"}, [
        {"id": "e1", "role": "AXButton", "title": "New Note"}, {"id": "e2", "role": "AXButton", "title": "Share"},
        {"id": "e3", "role": "AXButton", "title": "Delete", "layer": "sheet"},
        {"id": "e4", "role": "AXButton", "title": "OK"}, {"id": "e5", "role": "AXButton", "title": "OK"}], None)
    assert parse_line("e3 Button 'Delete' [sheet]")["layer"] == "sheet"
    rec = store.recorder("make a note and share it")
    rec.step("Notes", None, view, {"do": "click", "id": "e1"})
    rec.step("Notes", None, view, {"do": "click", "id": "e2"})
    rec.step("Notes", None, view, {"do": "click", "id": "e3"})
    assert rec.steps[2]["do"] == "plan" and "dialog" in rec.steps[2]["why"]
    assert rec.finish(True, view)
    r = store.all()[0]
    assert [s["do"] for s in r["steps"]] == ["click", "click"] and r["handoff"] == "a step inside a dialog"
    rec = store.recorder("press ok twice please")
    rec.step("Notes", None, view, {"do": "click", "id": "e4"})
    assert rec.steps[0]["do"] == "plan" and "one clear match" in rec.steps[0]["why"]


def test_resolve_needs_one_enabled_match_in_a_whole_view():
    t = {"role": "button", "label": "Go", "nth": 0, "count": 1}
    one = [{"id": "w1", "role": "button", "label": "Go", "disabled": False, "layer": ""}]
    assert recipes.resolve(t, one)["id"] == "w1"
    assert recipes.resolve(t, [dict(one[0], disabled=True)]) is None
    assert recipes.resolve(t, one + [dict(one[0], id="w2")]) is None
    assert recipes.resolve(t, [dict(one[0], layer="dialog")]) is None
    full = one + [{"id": f"w{i}", "role": "link", "label": str(i)} for i in range(2, 91)]
    assert len(full) == 90 and recipes.resolve(t, full) is None          # a view filled to its cap


def test_risky_request_drops_the_committing_step(store):
    pages = {"https://pay.example.com/": {"title": "Pay", "els": [
        {"role": "text field", "label": "Amount"}, {"role": "text field", "label": "Note"},
        {"role": "button", "label": "Next"}]}}
    hands = FakeHands(pages, "https://pay.example.com/")
    rec, final = record(store, hands, "pay the electricity bill of 120", [[
        {"do": "click", "on": "Next"}, {"do": "type", "on": "Amount", "text": "120"},
        {"do": "type", "on": "Note", "text": "electricity", "submit": True}, {"do": "key", "keys": "return"}]])
    assert rec.finish(True, final)
    r = store.all()[0]
    assert [s["do"] for s in r["steps"]] == ["click", "type"] and r["confirm"] == "the step that sends it"


def test_risky_request_never_matches_a_plain_recipe(store):
    saved_signup(store)
    assert store.match("fill the signup form with a@b.co and name delete everything") is None


# ------------------------------------------------------------------ persistence and Accessibility apps
def test_persistence_round_trip(store, tmp_path):
    saved_signup(store)
    again = Recipes(tmp_path / "recipes.json", retry_wait=0)
    assert again.all() == store.all()
    assert again.match("fill the signup form with x@y.io and name Xi")
    assert [p.name for p in tmp_path.iterdir()] == ["recipes.json"]          # no temp files left behind
    (tmp_path / "recipes.json").write_text("{not json")
    assert Recipes(tmp_path / "recipes.json").all() == []
    assert again.forget(again.all()[0]["id"]) and Recipes(tmp_path / "recipes.json").all() == []


def test_recording_the_same_request_again_replaces_it(store):
    saved_signup(store)
    saved_signup(store)
    assert len(store.all()) == 1


class FakeAX:
    """An Accessibility app view: ids change on every read."""

    def __init__(self):
        self.n, self.acts = 0, []

    def _view(self):
        els = []
        for role, title in (("AXButton", "New Note"), ("AXTextField", "Search"), ("AXButton", "Share")):
            self.n += 1
            els.append({"id": f"e{self.n}", "role": role, "title": title})
        self.ids = {e["id"]: e["title"] for e in els}
        return axtable.format_ax({"name": "Notes", "window_title": "Notes"}, els, None)

    def see(self, app="", query="", max_items=90):
        return self._view()

    def act(self, steps, app=""):
        self.acts.append([(s["do"], self.ids.get(s.get("id")), s.get("text")) for s in steps])
        return "Done: ok\n\nNow:\n" + self._view()


def test_ax_recipe_replays_in_one_batch(store):
    ax = FakeAX()
    rec, final = record(store, ax, "search my notes for groceries", [[
        {"do": "click", "on": "Search"}, {"do": "type", "on": "Search", "text": "groceries", "submit": True}]], app="Notes")
    assert rec.finish(True, final)
    ax2 = FakeAX()
    ok, log = store.replay(*store.match("search my notes for train times"), ax2)
    assert ok, log
    assert ax2.acts == [[("click", "Search", None), ("type", "Search", "train times")]]
