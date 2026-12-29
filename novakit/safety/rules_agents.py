"""Typed text that starts another agent or turns its safety checks off: Nova's own commands and the known launchers."""
from __future__ import annotations

import re
from novakit.safety import shellcheck


# Windows shell commands that delete, format, kill or run encoded scripts,
# at a command position (gate.py WINDOWS_DENY_TEXT). Match command positions
# (including shell wrappers and pipelines) instead of blocking ordinary prose
# such as "please format the report". Applied only when the input goes to a
# Windows system: on a Mac "del" at the start of a chat line is just a word.
WINDOWS_DENY_TEXT = re.compile(
    r"""(?:^|[;&|({'\r\n"]|\b(?:cmd|powershell|pwsh)(?:\.exe)?\s++(?:[/-]\w+\s++)*)\s*+
        @?(?:(?:[a-z]:)?[^\s;&|(){}<>'":]*[\\/])?
        (?:
            (?:del|erase|rd|rmdir|deltree|diskpart|shutdown|taskkill|bcdedit|cipher\s+/w|
               remove-item|ri|rm|clear-disk|initialize-disk|format-volume|remove-partition|
               remove-volume|stop-computer|restart-computer|stop-process|invoke-expression|iex)
               (?:\.exe)?(?=[\s/;"']|$)
          | format(?:\.com|\.exe)?\s+(?:[a-z]:|/)
          | sc(?:\.exe)?\s+delete\b
          | reg(?:\.exe)?\s+(?:delete|import|restore)\b
          | vssadmin(?:\.exe)?\s+delete\b
          | (?:powershell|pwsh)(?:\.exe)?\s+(?:-\w+\s+)*-e(?:nc(?:odedcommand)?)?\s
        )""",
    re.I | re.X,
)


# Typing a command that starts another agent (Freefall public #63: the model retyped a `freefall run --live --yes-live
# ...` it saw on screen into a terminal and pressed Return). Such a command asks; one that also turns the new agent's
# checks off is refused. The CLI accepts flag prefixes, so `--yes` is --yes-live and `--no-c` is --no-confirm. The
# line is read as a command line (shellcheck.parse): the program is the word at the command position, whatever its
# path or quoting. This sees a command typed in one go only: not history recall, an alias, or a command typed in
# pieces. Nova's own launcher (`nova start`, `nova restart`) counts too.
_OWN_CLIS = frozenset({"freefall", "nova", "freefall-client", "nova-client"})
_OWN_SUBCOMMANDS = frozenset({"run", "serve", "connect", "mcp", "start", "restart"})


# --yes-live, --no-confirm and their prefixes; connect's --confirmations off and --confirm yes (a headless client
# then says yes to every confirmation).
_OWN_CHECKS_OFF = re.compile(r"--y[\w-]*|--no-c[\w-]*|--confirmations=(?:off)|--confirm=(?:yes)", re.I)


# The documented flags other coding and computer agents take to turn their own approval checks off. A flag is a
# documented spelling, so this one stays a list: no structure tells `--yolo` from `--verbose`. It applies to any
# command typed into a terminal, whatever the program is called.
_AGENT_CHECKS_OFF = re.compile(
    r"--dangerously[\w-]*|--yolo|--full-auto|--yes-always|--auto-approve[\w-]*|--approval-mode=yolo|"
    r"--permission-mode=bypass\w*", re.I)


_LAUNCHERS = ("uvx", "pipx", "uv")


def _own_cli(a: list) -> int:
    """Where the arguments of our own CLI start in the command words, or -1: `freefall run`, `/x/nova start`,
    `python3 -m freefall run`, `uvx freefall serve`."""
    k = 0
    while k < len(a) and (a[k].rsplit("/", 1)[-1] in _LAUNCHERS or a[k] in ("run", "tool")):
        k += 1
    if k >= len(a):
        return -1
    base = a[k].lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1].removesuffix(".exe")
    if re.fullmatch(r"(?:python[\d.]*|py)", base):
        rest = a[k + 1:]
        if "-m" in rest:
            i = rest.index("-m")
            if i + 1 < len(rest) and rest[i + 1].lower().split(".")[0] in ("freefall", "nova"):
                return k + 1 + i + 2
        return -1
    return k + 1 if base in _OWN_CLIS else -1


def _confirm_off(args: list) -> bool:
    """`--confirmations off` and `--confirm yes` as two words."""
    return any(w == "--confirmations" and n.lower() == "off" or w == "--confirm" and n.lower() == "yes"
               for w, n in zip(args, args[1:]))


def starts_agent(text: str, terminal: bool = False) -> str | None:
    """'deny' when the text runs a Freefall (or Nova) agent with its checks off, or, in a terminal, any command with
    a documented agent flag that turns approvals off; 'confirm' when it runs one of our agents at all; else None."""
    script, _subs = shellcheck.parse(text)
    found = None
    for pipeline in script:
        for cmd in shellcheck._commands(pipeline):
            a = shellcheck.effective(cmd.argv)
            args = _own_cli(a)
            if 0 <= args < len(a) and a[args].lower() in _OWN_SUBCOMMANDS:
                if any(_OWN_CHECKS_OFF.fullmatch(w) for w in a[args:]) or _confirm_off(a[args:]):
                    return "deny"
                found = "confirm"
            elif terminal and (any(_AGENT_CHECKS_OFF.fullmatch(w) for w in a[1:])
                               or any(w == "--approval-mode" and n.lower() == "yolo" or w == "--permission-mode" and
                                      n.lower().startswith("bypass") for w, n in zip(a, a[1:]))):
                return "deny"
    return found
