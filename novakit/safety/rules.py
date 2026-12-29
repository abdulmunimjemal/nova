"""Nova's action safety rules: allow, ask or block one computer-use action.

The safety gate has two layers, as in Freefall's gate (src/freefall/safety/gate.py):

- check_action(name, inp, ctx), here: the structural rules. It answers in well
  under 5 ms, offline, with no model call.
- gate(name, inp, ctx, scorer=...), in gate.py: check_action, then, for an
  action the rules let through that can still change something, the risk
  model's score alone decides. When the model cannot answer, structural_ask
  (here) decides from the shape of the step, never from its words.

Around them, in novakit/safety/: approvals.py (one spoken yes per action),
frames.py (stale-frame refusal for pixel actions), opening.py (safe open
targets), drawing.py (drawing limits and the signature rule), redact.py and
disclosure.py.

`name` is the computer-use action (left_click, type, key, scroll,
left_click_drag, ...), `inp` its input (coordinate, text, ...), and `ctx`
what Nova knows about the screen at that moment:

    front_app     the frontmost app's name (shown to the model and in logs; the rules never read it)
    front_bundle  its bundle id: what it declares about itself (appkind.py: schemes, category, document roles)
                  tells the rules what kind of app it is. web: True for a step that acts inside a web page
    window_title  its front window's title
    focused       the focused element: {role, subrole, title, secure}
    target        the element under the click or drop point:
                  {role, subrole, title, description, ancestor, dialog}
                  (ancestor: the nearest named ancestor of an unnamed
                  element; dialog: the title and text of the dialog, sheet
                  or alert it sits in)
    secure_input  optional bool: macOS Secure Event Input is on (if absent,
                  it is read from Carbon here, about 0.01 ms)
    strict        optional bool: Freefall's live-agent rule, raw coordinates
                  are trusted only near an element found this turn
    known         with strict: what find()/elements() returned, as frames
                  {x,y,w,h} or points (x, y), in the same space as the
                  action's coordinates
    held          optional set of keys held down ("cmd", "mouse"): a key or
                  typed text under them is checked as the chord it makes
    platform      optional "macos" | "windows" | "linux": the system that
                  receives the input (default: a front app that declares a
                  remote desktop protocol means Windows rules too)
    task          optional: the user's words for this task (an action on an
                  unknown target is judged by them)

Policy (the user's rules):
- block: typing into a secret field (a secure text field, a web input of type
  password or with a credential, one-time-code or card autocomplete token, or
  while Secure Event Input is on; never judged by the field's name);
  the user types passwords themselves. Clicking a browser's saved-password
  autofill is allowed. Also block shell text that wipes disks or runs a
  script from the network (Freefall's deny rules).
- ask: send shortcuts, Finder delete shortcuts, quitting an app, closing any
  window or tab, typing a command that starts another agent, drawing on a
  signature, and whatever the risk check rates high (what a button or a
  dialog says is the model's to read, not a word list's).
- allow: everything else: navigating, clicking, scrolling, typing ordinary
  text (URLs, searches, drafts), Return in an address bar or search box.

The word lists, shell deny rules and combos below are ported from Freefall
(github.com/walidboulanouar/freefall, upstream commit e369e3e), under its
MIT license:

    MIT License

    Copyright (c) 2026 Freefall contributors

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
"""


from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path

from novakit.safety import appkind, opening, shellcheck, signals
from novakit.safety import rules_text
from novakit.safety import rules_keys
from novakit.safety import rules_agents
from novakit.safety import rules_elements


# ---- From freefall/safety/gate.py: combos and typed text (the shell rules are in shellcheck.py) ----


# Apps that pass the keyboard on to another computer (a remote desktop) declare a remote desktop protocol (appkind.remote):
# what is typed there runs on Windows or Linux, so the Windows and Linux rules apply as well as the Mac ones.


# ---- From freefall/safety/gate.py: the fast path and sensitive field names ----


# ---- Element names, dialogs and ancestors (Freefall commands.py, ElementContext.swift) ----


# ---- Nova policy ----

READ_ONLY = {"screenshot", "mouse_move", "cursor_position", "wait", "zoom", "scroll", "left_mouse_down"}
CLICKS = {"left_click", "double_click", "triple_click", "middle_click", "right_click"}
TEXT_ACTIONS = {"type"}
KEY_ACTIONS = {"key", "hold_key"}
DROPS = {"left_click_drag", "left_mouse_up"}

SETTING_ROLES = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXSlider", "AXSwitch",
    "AXMenuItem", "AXComboBox", "AXIncrementor", "AXToggle",
}
# A saved-password autofill suggestion: a menu or list row offered while a secret field has the focus. Picking it
# fills the form; it does not sign in.
AUTOFILL_ROLES = {"AXMenuItem", "AXRow", "AXCell"}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXSecureTextField"}
LINE_ROLES = {"AXTextField", "AXSearchField", "AXComboBox"}



def ok(reason: str = "") -> dict:
    return {"verdict": "allow", "reason": reason}


def ask(reason: str, **extra) -> dict:
    """extra: closes=True (quits or closes: asks even with confirmations off), control=True (presses one control
    whose name or dialog is risky: what remembered.py may keep a yes to)."""
    return {"verdict": "ask", "reason": reason, **extra}


def block(reason: str) -> dict:
    return {"verdict": "block", "reason": reason}




_carbon = None


def secure_input_on() -> bool:
    """macOS Secure Event Input (a password field somewhere has keyboard
    focus, or an app turned it on): Carbon IsSecureEventInputEnabled."""
    global _carbon
    if sys.platform != "darwin":
        return False
    try:
        if _carbon is None:
            _carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
            _carbon.IsSecureEventInputEnabled.restype = ctypes.c_bool
        return bool(_carbon.IsSecureEventInputEnabled())
    except (OSError, AttributeError):
        return False


def _text(el: dict | None) -> str:
    if not el:
        return ""
    return " ".join(str(el.get(k) or "") for k in ("title", "description", "label", "value_hint")).strip()


def _name(el: dict | None) -> str:
    t = _text(el)
    return f'{(el or {}).get("role", "element")} "{t[:60]}"' if t else str((el or {}).get("role") or "element")


def _is_secure(el: dict | None) -> bool:
    """A secret field by its own structure (signals.holds_secret), never by its name."""
    return signals.holds_secret(el)


def _chat_context(ctx: dict) -> bool:
    """Return in the focused box sends: the front app declares itself a messaging app (appkind.messaging)."""
    return appkind.messaging(ctx)


def _message_box(el: dict | None, ctx: dict) -> bool:
    """The focused element is a text area in a messaging or mail app (Return or Cmd+Return there can send)."""
    if not el:
        return False
    return str(el.get("role") or "") == "AXTextArea" and (_chat_context(ctx) or appkind.mail(ctx))


def _click(ctx: dict, target: dict | None) -> dict:
    role = str((target or {}).get("role") or "")
    names = rules_elements.element_names(target)
    dialog = rules_elements.element_dialog(target)
    if not target or not (names or role or dialog):
        return ok("nothing known under the point")
    if role in AUTOFILL_ROLES and signals.holds_secret(ctx.get("focused")):
        return ok("saved-password autofill")
    if role in TEXT_ROLES or role == "AXSecureTextField":
        return ok("focuses a field")  # typing into it is checked on its own
    if appkind.settings(ctx) and role in SETTING_ROLES:
        return ask(f"changes a system or password setting ({_name(target)})")
    if role in SETTING_ROLES - {"AXMenuItem"} and target.get("page_secret"):
        return ask(f"changes a setting on a page that takes a password or a code ({_name(target)})")
    return ok()


def _combo(keys: set[str], platform: str) -> dict | None:
    """The ask for a combo that deletes files, quits or closes, or sends; else None."""
    c = rules_keys.combos_for(platform)
    combo = "+".join(sorted(keys))
    if any(k <= keys for k in c["close"]):
        return ask(f"{rules_keys.CLOSE_REASON} ({combo}), which can lose unsaved work", closes=True)
    if any(k <= keys for k in c["send"]):
        return ask(f"a send shortcut ({combo})")
    if any(k <= keys for k in c["confirm"]):
        return ask(f"deletes the selection ({combo})")
    return None


def _spreadsheet(ctx: dict) -> bool:
    """Typing into a spreadsheet, slides or a document: Tab and Return only move between cells, indent or start a
    new line or slide there; nothing is sent. The cell and table roles say it, and so does an app that declares it
    edits documents."""
    role = str((ctx.get("focused") or {}).get("role") or "")
    return role in ("AXCell", "AXTable") or appkind.documents(ctx)


# A terminal tab whose title starts with a spinner or braille glyph has a program running in it (agent sessions mark
# theirs so); so does one whose text area does not end in a shell prompt. Typed text goes to that program, not to a
# shell: Nova once typed a command into the user's own agent session.
BUSY_TERMINAL_GLYPH = re.compile(r"^\s*[\u2733\u273b\u273d\u2736\u2722\u2726\u25d0-\u25d3\u2800-\u28ff\u00b7]")


def busy_terminal(ctx: dict) -> str | None:
    """What runs in a terminal tab, from its title glyph or from the text area's last line; None for a shell (or
    when nothing can be told)."""
    if BUSY_TERMINAL_GLYPH.search(str(ctx.get("window_title") or "")):
        return "an agent session"
    if (ctx.get("focused") or {}).get("at_prompt") is False:
        return "a program"
    return None


def command_refused(text: str, ctx: dict, wipe: bool = True) -> str:
    """Why this text must not run as a command line, or "". Wiping commands and privilege escalation are always on
    (wipe: typed text; the shell tool leaves its own ask for them); remote scripts follow the setting
    safety.block_remote_scripts (ctx block_remote_scripts, on unless the user turned it off), which the safety level
    never weakens."""
    return shellcheck.check(text, remote=ctx.get("block_remote_scripts") is not False, wipe=wipe,
                            cwd=str(ctx.get("cwd") or ""))


def _type(text: str, ctx: dict) -> dict:
    focused = ctx.get("focused") or {}
    secure = ctx.get("secure_input")
    if secure is None:
        secure = secure_input_on()
    if secure or _is_secure(focused):
        return block("typing into a password field is refused: the user types passwords themselves")
    why = command_refused(text, ctx)
    if why:
        return block(f"shell text that {why}")
    plat = rules_keys.platform_of(ctx)
    terminal = appkind.terminal(ctx)
    if terminal:
        prog = busy_terminal(ctx)
        if prog:
            # An ask, not a block: when the user told Nova to type there (an instruction for their agent),
            # the relaxed level lets it through; otherwise the text would land in a program by surprise.
            return ask(f"this terminal tab is running {prog}: typed text goes to it, not to a shell. "
                       "If the user did not mean that program, press cmd+t for a new tab and type there")
    # The Windows check reads the raw text: backslashes are path separators on Windows.
    if plat == "windows" and rules_agents.WINDOWS_DENY_TEXT.search(text):
        return block("Windows shell text that deletes, formats or kills")
    agent = rules_agents.starts_agent(text, terminal=terminal or plat != "macos")
    if agent == "deny":
        return block("starts another agent with its checks off")
    if agent == "confirm":
        return ask("starts another agent (a command that acts on the computer by itself)")
    held = rules_keys.held_keys(ctx)
    if held & rules_keys.CHORD_MODIFIERS:
        # Under a held Cmd, Control or Option each typed character is a
        # chord: hold cmd, hold shift, type "d" is Cmd+Shift+D.
        for ch in text:
            v = _combo(held | {rules_keys.typed_key(ch)}, plat)
            if v is not None:
                return v
    breaks = [i for i, ch in enumerate(text) if ch in rules_keys.LINE_BREAKS]
    if rules_keys._tab_then_press(text) and not _spreadsheet(ctx):     # cells: Tab and Return move between cells
        return ask("leaves the field with Tab, then presses Space or Return on whatever is next")
    if not breaks:
        return ok()
    role = str(focused.get("role") or "")
    if terminal:
        return ask("Return runs the typed command in the terminal")
    if _chat_context(ctx) or _message_box(focused, ctx):
        return ask("Return sends the message")
    single = len(breaks) == 1 and breaks[0] == len(text) - 1
    if single and (role in LINE_ROLES or not role):
        return ok("one line and Return")
    if role == "AXTextArea":
        return ok("line breaks in a document or a mail body")
    if _spreadsheet(ctx):
        return ok("rows in a spreadsheet")
    return ask("typed text presses Return several times")


def _key(combo: str, ctx: dict) -> dict:
    # A key goes down with every key already held: hold cmd, then Return,
    # is Cmd+Return (gate.py keys_down).
    keys = rules_keys.keys_of(combo) | rules_keys.held_keys(ctx)
    focused = ctx.get("focused") or {}
    role = str(focused.get("role") or "")
    plat = rules_keys.platform_of(ctx)
    c = rules_keys.combos_for(plat)
    if keys and not (keys - rules_keys.MODIFIER_KEYS):
        return ok("a modifier alone does nothing yet")
    if any(k <= keys for k in c["close"]):
        # Quitting an app and closing a window or tab can lose unsaved work
        # and whatever the window held: they always ask, in every app, also
        # with confirmations off.
        return ask(f"{rules_keys.CLOSE_REASON} ({'+'.join(sorted(keys))}), which can lose unsaved work", closes=True)
    if any(k <= keys for k in c["send"]) or keys == {"control", "return"} and _message_box(focused, ctx):
        return ask("a send shortcut")
    if any(k <= keys for k in c["confirm"]) and role not in TEXT_ROLES:
        return ask("deletes the selection (moves it to the Trash or deletes it for good)")
    if keys == {"return"}:  # Shift+Return is a new line in chat apps
        if appkind.terminal(ctx):
            return ask("Return runs the command in the terminal")
        if _chat_context(ctx) and role in TEXT_ROLES or _message_box(focused, ctx):
            return ask("Return sends the message")
        return ok()
    return ok()


def _open(name: str) -> dict:
    """Open an app, a folder or a link: only safe targets (open_link, open_path_ok)."""
    n = name.strip()
    if not n:
        return ask("nothing named to open")
    if n.startswith(("/", "~")):
        why = opening.open_path_ok(n)
        return block(why) if why else ok()
    if opening._SCHEME.match(n):       # a bare name or domain is checked again by whatever opens it
        why = opening.open_link(n)[1]
        if why:
            return block(why)
    return ok()


def _drop(ctx: dict, target: dict | None) -> dict:
    """A drop (the end of a drag, a mouse button let go) on `target`."""
    if not target:
        return ok()
    if names_signature(target):
        return ask(f"draws on {_name(target)}, which signs for the user")
    return ok()


RAW_TOLERANCE = 16  # Freefall live/agent.py RAW_TOLERANCE_PX
POINTER_ACTIONS = CLICKS | DROPS | {"mouse_move", "left_mouse_down"}
# Pointer actions that press or drop at a place picked from a screenshot:
# the stale-frame check applies to them.
PIXEL_ACTIONS = CLICKS | {"left_click_drag", "left_mouse_down", "left_mouse_up"}


def near_known(x: float, y: float, known) -> bool:
    for k in known or ():
        if isinstance(k, dict):
            f = k.get("frame", k)
            if f["x"] - RAW_TOLERANCE <= x <= f["x"] + f["w"] + RAW_TOLERANCE and \
                    f["y"] - RAW_TOLERANCE <= y <= f["y"] + f["h"] + RAW_TOLERANCE:
                return True
        elif abs(k[0] - x) <= RAW_TOLERANCE and abs(k[1] - y) <= RAW_TOLERANCE:
            return True
    return False


# A terminal command that only reads (the shell tool, and Return after a command typed in a terminal).
_READ_CMDS = {"clear", "cd", "ls", "pwd", "cat", "head", "tail", "wc", "echo", "grep", "rg", "which", "date", "whoami",
              "df", "du", "uptime", "tree", "file", "stat", "find", "less", "more", "sw_vers", "uname", "env",
              "pbpaste", "sleep", "mdfind", "mdls", "sort", "uniq", "cut", "basename", "dirname", "realpath"}
_READ_GIT = {"log", "status", "diff", "show", "branch", "remote", "blame", "shortlog", "describe", "rev-parse", "tag"}
_UNSAFE_SHELL = re.compile(r"[>`]|\$\(|<\(|\bsudo\b|-delete\b|-exec\b|-execdir\b|-ok\b|--output\b|\benv\s+\w+=")


def read_only_command(text: str) -> bool:
    """A terminal command that only reads: every part (split on && ; | and newlines) starts with a reading
    command (git only with a reading subcommand), with no redirect, command substitution, sudo, or find
    -exec/-delete. Anything else is not read-only."""
    t = str(text or "").strip()
    if not t or _UNSAFE_SHELL.search(t):
        return False
    for part in re.split(r"&&|\|\||[;|\n\r]", t):
        words = part.split()
        if not words:
            continue
        cmd = words[0]
        if cmd == "git":
            sub_ = next((w for w in words[1:] if not w.startswith("-")), "")
            if sub_ not in _READ_GIT or (sub_ in ("branch", "tag", "remote") and len(words) > 2
                                         and not all(w.startswith("-") for w in words[2:])):
                return False
        elif cmd not in _READ_CMDS:
            return False
    return True


# Roles of controls that are pressed (not typed into): Return or Space on one of them presses it.
PRESS_ROLES = {"AXButton", "AXMenuButton", "AXPopUpButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem"}


def structural_ask(name: str, inp: dict, ctx: dict) -> str:
    """Why a step asks when the risk model cannot answer in time (or at all), or "". Structure only, no words:
    a step the user's own request asked for runs (ctx from_user); anything else that would change something outside
    Nova asks once: a click on a control inside a dialog, Return or Space on a focused button, a send shortcut."""
    if ctx.get("from_user"):
        return ""
    if name in CLICKS and name != "right_click":
        target = ctx.get("target") or {}
        if rules_elements.element_dialog(target) and str(target.get("role") or "") not in TEXT_ROLES:
            return f"a click inside a dialog ({rules_elements.describe(target)}) and the risk check could not answer"
        return ""
    if name in KEY_ACTIONS:
        keys = rules_keys.keys_of(str(inp.get("text") or inp.get("key") or "")) | rules_keys.held_keys(ctx)
        focused = ctx.get("focused") or {}
        if keys & rules_keys.FOCUS_KEYS and not keys & rules_keys.MODIFIER_KEYS and str(focused.get("role") or "") in PRESS_ROLES:
            return f"{'+'.join(sorted(keys))} presses {_name(focused)} and the risk check could not answer"
        if any(k <= keys for k in rules_keys.combos_for(rules_keys.platform_of(ctx))["send"]):
            return "a send shortcut and the risk check could not answer"
    return ""


def _strict(name: str, inp: dict, ctx: dict) -> dict | None:
    if not ctx.get("strict") or name not in POINTER_ACTIONS:
        return None
    pts = [inp[k] for k in ("coordinate", "start_coordinate") if inp.get(k) is not None]
    for x, y in pts:
        if not near_known(float(x), float(y), ctx.get("known")):
            return block("raw coordinates not near an element found this turn: find the target first")
    return None


def _document(inp: dict, ctx: dict) -> dict:
    """A document write: a new file in the home folder, or a file the request named, goes; a file outside the home
    folder, or an existing file the request did not name, asks."""
    if str(inp.get("do") or "") == "read":
        return ok("reads a document")
    home = Path.home().resolve()
    p = Path(os.path.expanduser(str(inp.get("path") or "")))
    p = (p if p.is_absolute() else home / p).resolve()
    if home != p and home not in p.parents:
        return ask(f"writes {p.name} outside your home folder")
    if p.exists() and p.name.lower() not in rules_text.normalize(str(ctx.get("task") or "")):
        return ask(f"changes {p.name}, a file that was not named")
    return ok("a document in your home folder")


def check_action(name: str, inp: dict | None = None, ctx: dict | None = None) -> dict:
    """allow / ask / block for one computer-use action. Never raises: a
    malformed input asks."""
    inp = inp or {}
    ctx = ctx or {}
    try:
        refused = _strict(name, inp, ctx)
        if refused:
            return refused
        if name in READ_ONLY:
            return ok()
        if name in TEXT_ACTIONS:
            return _type(str(inp.get("text") or ""), ctx)
        if name in KEY_ACTIONS:
            return _key(str(inp.get("text") or inp.get("key") or ""), ctx)
        if name in CLICKS:
            if name == "right_click":
                return ok("opens a context menu")
            return _click(ctx, ctx.get("target"))
        if name in DROPS:
            return _drop(ctx, ctx.get("target"))
        if name == "copy_region":
            return ok("copies a picture of part of the screen")
        if name == "open":
            return _open(str(inp.get("text") or inp.get("name") or ""))
        if name == "document":
            return _document(inp, ctx)
        if name == "shell":
            why = command_refused(str(inp.get("text") or ""), ctx, wipe=False)
            if why:
                return block(f"the terminal command {why}")
            if read_only_command(str(inp.get("text") or "")):
                return ok("a terminal command that only reads")
            return ask("the terminal command can change things on this Mac")
        return ask(f"unknown action {name!r}")
    except Exception as exc:  # a bug here must not let an action through unchecked
        return ask(f"safety check failed: {type(exc).__name__}")


# ---- Signature boxes (the drop rule here, and drawing.py) ----

SIGNATURE = re.compile(
    r"\b(signatures?|sign here|sign below|e-?sign(?:ature)?|initials?|initial here|autograph|"
    r"unterschrift|unterschreiben|firma|signer|assinatura|assinar|подпись|подписать)\b|"
    r"توقيع|हस्ताक्षर|签名|簽名|签字|署名|サイン|서명",
    re.I,
)


def names_signature(el: dict | None) -> bool:
    """The element (or the dialog it sits in) is a signature or initials box."""
    if not el:
        return False
    texts = rules_elements.element_names(el) + [rules_elements.element_dialog(el), str(el.get("ancestor") or "")]
    return any(t and any(SIGNATURE.search(r) for r in rules_text.readings(t)) for t in texts)
