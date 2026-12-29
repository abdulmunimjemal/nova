"""Deleting happens when the person asked for it, and is never assumed (24 Dec 2026: Nova deleted a chat nobody named). A step
that deletes runs when their request asks to delete; otherwise it asks, naming what goes, at every safety level, and their yes
covers the rest of that request. A go-ahead ("do it all") never stands for a delete.

Deleting is told from the step: a click on a control whose own short name says it deletes, Return or Space on such a control,
the delete keys while no text field has the focus (Finder, Mail and most lists delete the selected item that way), or a
terminal command that deletes files or branches (shellcheck.py refuses the wiping ones outright). Asked for is told from the
request's words, by the same names: the one place Nova reads a request for a fixed word besides "stop"."""
from __future__ import annotations

import re
import shlex

from novakit.safety import rules
from novakit.safety import rules_keys as Rkeys
from novakit.safety import rules_text as Rtext
from novakit.safety import rules_elements as Relements

# The names of a deleting control in the languages Nova's users write in. A control's name, never what the person said.
_WORDS = re.compile(
    r"\b(?:delete|deleting|remove|trash|erase|discard|clear|wipe|purge|unsend|"
    r"حذف|احذف|مسح|امسح|إزالة|ازالة|"
    r"supprimer|effacer|löschen|entfernen|eliminar|borrar|apagar|excluir|elimina|cancella|rimuovi|usuń|удалить|sil)\b"
    r"|删除|削除|삭제",
    re.IGNORECASE)
_NOT_ASKED = re.compile(r"\bclear\b", re.IGNORECASE)   # "is that clear?" asks for nothing; a control named Clear still deletes
DELETE_KEYS = {"delete", "forwarddelete"}
SHELL_DELETERS = {"rm", "rmdir", "unlink", "shred", "trash", "srm"}
_RUNNERS = {"sudo", "env", "command", "nohup", "time", "xargs", "nice"}


def _shell_deletes(cmd: str) -> str:
    """The program in this command line that deletes, or ""."""
    for part in re.split(r"&&|\|\||[;|&\n]", cmd or ""):
        try:
            a = shlex.split(part)
        except ValueError:
            a = part.split()
        while a and (a[0] in _RUNNERS or "=" in a[0]):
            a = a[1:]
        if not a:
            continue
        prog = a[0].rsplit("/", 1)[-1]
        if prog in SHELL_DELETERS:
            return " ".join(a[:3])
        if prog == "find" and "-delete" in a:
            return "find ... -delete"
        if prog == "git" and len(a) > 1 and (a[1] == "clean" or (a[1] == "branch" and {"-d", "-D", "--delete"} & set(a))
                                              or (a[1] == "push" and ("--delete" in a or any(x.startswith(":") for x in a[2:])))):
            return " ".join(a[:3])
        if prog == "mv" and any(".Trash" in x for x in a[1:]):
            return "mv ... ~/.Trash"
    return ""


def _deleting_name(el: dict | None) -> str:
    """The element's own short name when it says it deletes, else ""."""
    for n in Relements.element_names(el):
        if len(n.split()) <= Relements.CONTROL_MAX_WORDS and _WORDS.search(Rtext.normalize(n)):
            return n
    return ""


def deletes(name: str, inp: dict, ctx: dict) -> str:
    """Why this step deletes something, or "": the reason names the control."""
    inp, ctx = inp or {}, ctx or {}
    target, focused = ctx.get("target"), ctx.get("focused")
    if name == "shell":
        what = _shell_deletes(str(inp.get("text") or ""))
        return f"deletes files: {what}" if what else ""
    if name in rules.CLICKS and isinstance(target, dict) and _deleting_name(target):
        return f"deletes: {Relements.describe(target)}"
    if name in rules.KEY_ACTIONS:
        keys = Rkeys.keys_of(str(inp.get("text") or inp.get("key") or "")) | Rkeys.held_keys(ctx)
        on = focused if isinstance(focused, dict) else None
        if keys & Rkeys.FOCUS_KEYS and _deleting_name(on):
            return f"deletes: {Relements.describe(on)}"
        if keys & DELETE_KEYS and not (on and str(on.get("role") or "") in rules.TEXT_ROLES):
            return "deletes the selected item (" + "+".join(sorted(keys)) + ")"
    return ""


def asked(request: str) -> bool:
    """Their request asks to delete something ("scroll through them and delete the spam")."""
    return bool(_WORDS.search(_NOT_ASKED.sub(" ", Rtext.normalize(request or ""))))
