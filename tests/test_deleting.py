"""Deleting happens when the person asked for it and is never assumed: a delete runs when the request asks to delete, else it
asks at every safety level; their yes covers the rest of that request; a go-ahead never stands for a delete."""
import pytest

from novakit.hands import shell
from novakit.safety import deleting

from test_shell_tool import a_brain


@pytest.fixture
def ran(monkeypatch):
    got = []                                           # never the real terminal
    monkeypatch.setattr(shell, "run", lambda cmd, folder="", timeout_s=None: got.append(cmd) or "ok\n[exit code 0]")
    return got

CHAT_DIALOG = {"role": "AXButton", "title": "Delete chat", "dialog": "Delete chat with a contact?"}


@pytest.mark.parametrize("target", [CHAT_DIALOG, {"role": "AXButton", "title": "Move to Trash"},
                                    {"role": "AXMenuItem", "title": "Remove from list"}, {"role": "button", "label": "حذف"},
                                    {"role": "AXButton", "description": "Discard draft"}, {"role": "AXButton", "title": "Clear chat"}])
def test_a_click_on_a_control_that_deletes_is_a_delete(target):
    assert deleting.deletes("left_click", {}, {"target": target}).startswith("deletes")


@pytest.mark.parametrize("target", [{"role": "AXButton", "title": "Send"}, {"role": "AXButton", "title": "Archive"},
                                    {"role": "AXRow", "title": "How to delete a git branch safely and keep your history clean"},
                                    {"role": "AXLink", "title": "Settings"}, {}])
def test_other_clicks_and_long_texts_that_mention_deleting_are_not(target):
    assert deleting.deletes("left_click", {}, {"target": target}) == ""


def test_the_delete_keys_delete_only_outside_a_text_field():
    assert deleting.deletes("key", {"text": "cmd+BackSpace"}, {"focused": {"role": "AXOutline"}})
    assert deleting.deletes("key", {"text": "BackSpace"}, {"focused": {"role": "AXTextField"}}) == ""
    assert deleting.deletes("key", {"text": "Return"}, {"focused": {"role": "AXButton", "title": "Delete"}})
    assert deleting.deletes("key", {"text": "Return"}, {"focused": {"role": "AXButton", "title": "Reply"}}) == ""


@pytest.mark.parametrize("cmd", ["rm a.txt", "sudo rm -f x", "find . -name '*.pyc' -delete", "git branch -D old",
                                 "git status && rm b", "mv x ~/.Trash/", "echo hi; trash y"])
def test_terminal_commands_that_delete(cmd):
    assert deleting.deletes("shell", {"text": cmd}, {}).startswith("deletes files")


@pytest.mark.parametrize("cmd", ["ls -la", "python3 my_script.py", "grep rm notes.txt", "git log", "mv a b"])
def test_terminal_commands_that_do_not(cmd):
    assert deleting.deletes("shell", {"text": cmd}, {}) == ""


@pytest.mark.parametrize("request_words,want", [("scroll through my inbox and delete the spam", True),
                                                 ("remove the old builds", True), ("احذف هذه الرسائل", True),
                                                 ("move it to the trash", True), ("is that clear?", False),
                                                 ("send Jonas the report", False), ("archive these", False)])
def test_asked_to_delete_is_read_from_the_request(request_words, want):
    assert deleting.asked(request_words) is want


@pytest.mark.parametrize("level", ["off", "relaxed", "careful"])
def test_a_terminal_delete_runs_when_asked_for_and_asks_otherwise(level, ran):
    b = a_brain(ran)
    b.settings.data["safety"]["level"] = level
    b.note_user_turn("tidy my desktop")
    assert b.run_shell_tool({"command": "rm old.log"}).startswith("Needs a spoken yes")      # not assumed
    b.note_user_turn("yes", True)
    assert b.run_shell_tool({"command": "rm old.log"}).startswith("ok")
    assert b.run_shell_tool({"command": "rm notes.txt"}).startswith("Needs a spoken yes")    # one exact command per yes
    b.note_user_turn("delete the old logs")
    assert b.run_shell_tool({"command": "rm older.log"}).startswith("ok")                    # asked for
    assert ran == ["rm old.log", "rm older.log"]


def _click(b, title, dialog=""):
    target = {"role": "AXButton", "title": title, **({"dialog": dialog} if dialog else {})}
    return b._safety("left_click", {}, {"target": target, "front_app": "Mail", "from_user": True})["verdict"]


@pytest.mark.parametrize("level", ["off", "relaxed", "careful"])
def test_a_click_that_deletes_runs_when_asked_for_and_is_never_assumed(level):
    b = a_brain([])
    b.settings.data["safety"]["level"] = level
    b.note_user_turn("scroll through my inbox and delete the spam")
    assert _click(b, "Delete") == "allow" and _click(b, "Delete") == "allow"      # asked for: every delete of it runs
    b.note_user_turn("now reply to Dana")
    assert _click(b, "Delete chat", "Delete chat with Dana?") == "ask"            # not asked for: never assumed
    b.note_user_turn("yes", True)
    b._yes_once = True                                                            # the spoken yes, as tools.py hands it on
    assert _click(b, "Delete chat", "Delete chat with Dana?") == "allow"
    b._yes_once = False
    assert _click(b, "Delete") == "allow"                                         # their yes covers the rest of the request
    b.note_user_turn("do it all, don't ask")
    b.give_go_ahead("everything")
    assert _click(b, "Delete") == "ask"                                           # a go-ahead never stands for a delete
