"""Dangerous terminal commands, read as a command line and not as text: the line is split with shlex into commands,
pipelines and substitutions, and the check looks at how they are connected.

Blocked when remote scripts are not allowed (the setting safety.block_remote_scripts, on by default and only the user
can turn it off):
- the output of a network fetch flows into an interpreter or a shell: a pipe, a process substitution (`sh <(...)`,
  `curl ... > >(sh)`), a command substitution handed to one (`sh -c "$(...)"`, `eval "$(...)"`) or a here-string;
- a file a fetch wrote on the same line is then run (`curl -o f url && sh f`, `... ; ./f`);
- a file is run that carries the com.apple.quarantine attribute, which macOS puts on what was downloaded.
A script of the user's own (`python3 my_script.py`) runs: an interpreter given a file to read is not reading the pipe.

What counts as a fetch: a command with a network URL among its arguments (or a host and path that is no file on this
Mac), or a downloader program. What counts as an interpreter: a shell the system lists in /etc/shells, a program that
scripts on this Mac name in their `#!` line (python, perl, node ...), or the shell's own eval and source. Neither is
a list written here; the downloader names are the one exception (a URL held in a variable hides the structure).

Always blocked, whatever the setting: wiping commands (recursive force remove, mkfs, dd from a device, erasing a disk,
turning off system integrity protection, a fork bomb) and privilege escalation. These are read at the command
position, so a sentence that merely mentions them is not blocked.
"""
from __future__ import annotations

import ctypes
import os
import re
import shlex
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_DEPTH = 6                                       # substitutions inside substitutions inside -c strings ...
NETWORK_SCHEMES = frozenset({"http", "https", "ftp", "ftps", "sftp", "tftp", "gopher", "ws", "wss", "git"})
DOWNLOADERS = frozenset({"curl", "wget"})            # a URL kept in a variable hides the structure: these two stay named
# Programs that run the command that follows them: a download piped into `xargs sh` or `env sh` is piped into sh.
RUNNERS = frozenset({"env", "command", "exec", "nohup", "xargs", "busybox", "nice", "setsid", "time", "stdbuf",
                     "timeout", "sudo", "doas", "caffeinate", "unbuffer", "builtin"})
SHELL_EVAL = frozenset({"eval", "source", "."})      # the shell language's own ways to run text
CODE_FLAGS = frozenset({"-c", "-e", "-E", "--eval", "-m", "-p", "-l"})
STDIN_OPERANDS = frozenset({"-", "/dev/stdin", "/dev/fd/0"})
QUARANTINE = "com.apple.quarantine"

# ---- the interpreters this Mac has -------------------------------------------------------------------------

_interpreters: frozenset | None = None
_lock = threading.Lock()


def _base(name: str) -> str:
    """A program's name without its folder and version digits: /usr/bin/python3.12 -> python."""
    return re.sub(r"[\d.]+$", "", os.path.basename(str(name))) or os.path.basename(str(name))


def scan_shells(shells_file="/etc/shells") -> frozenset:
    """The login shells this Mac lists (and sh, which every Mac has)."""
    found: set[str] = {"sh"}
    try:
        with open(shells_file, encoding="utf-8", errors="replace") as f:
            found |= {_base(ln.strip()) for ln in f if ln.strip().startswith("/")}
    except OSError:
        pass
    return frozenset(found)


def scan_interpreters(path_dirs=None, shells_file="/etc/shells") -> frozenset:
    """The interpreters of this Mac: the shells it lists, and every program that an executable script in PATH names on
    its #! line (directly, or through env)."""
    found: set[str] = set(scan_shells(shells_file))
    for d in path_dirs if path_dirs is not None else os.environ.get("PATH", "").split(os.pathsep):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            try:
                if not os.access(p, os.X_OK) or os.path.isdir(p):
                    continue
                with open(p, "rb") as f:
                    head = f.read(160)
            except OSError:
                continue
            if head[:2] != b"#!":
                continue
            words = head[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split()
            if words and os.path.basename(words[0]) == "env":
                words = [w for w in words[1:] if not w.startswith("-") and "=" not in w][:1]
            if words:
                found.add(_base(words[0]))
    return frozenset(found)


def interpreters() -> frozenset:
    global _interpreters
    with _lock:
        if _interpreters is None:
            _interpreters = scan_interpreters()
        return _interpreters


_shells: frozenset | None = None


def shells() -> frozenset:
    global _shells
    with _lock:
        if _shells is None:
            _shells = scan_shells()
        return _shells


def set_interpreters(names, shell_names=None) -> None:
    """Replace the interpreters and the shells among them (tests); None scans again next time."""
    global _interpreters, _shells
    with _lock:
        _interpreters = None if names is None else frozenset(_base(n) for n in names)
        if names is None:
            _shells = None
        elif shell_names is not None:
            _shells = frozenset(_base(n) for n in shell_names)
        else:
            _shells = frozenset({"sh", "bash", "zsh", "dash"} & _interpreters)


# ---- files: quarantine ---------------------------------------------------------------------------------------

def quarantined(path: str) -> bool:
    """The file carries macOS's com.apple.quarantine attribute (it came from a download, an AirDrop or a mail)."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.getxattr.restype = ctypes.c_ssize_t
        libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32,
                                  ctypes.c_int]
        return libc.getxattr(os.fsencode(path), QUARANTINE.encode(), None, 0, 0, 0) >= 0
    except Exception:
        return False


# ---- reading a command line ----------------------------------------------------------------------------------

@dataclass
class Command:
    argv: list = field(default_factory=list)          # the words, quotes removed; substitutions are placeholders
    redirects: list = field(default_factory=list)     # (operator, target word)
    group: list | None = None                         # a ( ... ) or { ... } group: its script


_OPENERS = re.compile(r"\$\(|`|[<>]\(|(?:^|\s)=\(")
_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")


def _close(text: str, i: int) -> int:
    """The index of the ) that closes the ( just before text[i], or -1. Quotes and nesting are respected."""
    depth, quote = 1, ""
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c == "\\":
            i += 1
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _extract(text: str, subs: list) -> str:
    """The text with every substitution replaced by a placeholder word; the bodies go to `subs` as (kind, body).
    $(...) and `...` count inside double quotes, <( >( =( only outside quotes; single quotes hide everything."""
    if not _OPENERS.search(text):
        return text
    out, i, quote = [], 0, ""
    while i < len(text):
        c = text[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = ""
        elif c == "\\":
            out.append(text[i:i + 2])
            i += 1
        elif c == "$" and text[i + 1:i + 2] == "(" and text[i + 2:i + 3] != "(":
            j = _close(text, i + 2)
            if j < 0:
                out.append(c)
            else:
                subs.append(("$(", text[i + 2:j]))
                out.append(f"\x00{len(subs) - 1}\x00")
                i = j
        elif c == "`":
            j = text.find("`", i + 1)
            if j < 0:
                out.append(c)
            else:
                subs.append(("`", text[i + 1:j]))
                out.append(f"\x00{len(subs) - 1}\x00")
                i = j
        elif not quote and c in "<>=" and text[i + 1:i + 2] == "(" and (c != "=" or i == 0 or text[i - 1].isspace()):
            j = _close(text, i + 2)
            if j < 0:
                out.append(c)
            else:
                subs.append((c + "(", text[i + 2:j]))
                out.append(f"\x00{len(subs) - 1}\x00")
                i = j
        else:
            out.append(c)
            if c in "'\"":
                quote = "" if quote == c else (quote or c)
        i += 1
    return "".join(out)


_OPERATORS = re.compile(r"\|&|\|\||&&|;;|<<<|<<|>>|>&|>\||[();<>|&\n]")


def _tokens(text: str) -> list:
    lex = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    try:
        raw = list(lex)
    except ValueError:                       # an unclosed quote: read it as plain words
        raw = text.replace("\n", " ; ").split()
    out = []
    for t in raw:                            # shlex groups neighbouring operator characters: "|\n" is a pipe and a line break
        out.extend(_OPERATORS.findall(t) if t and not _OPERATORS.sub("", t) else [t])
    return out


_SEQUENCE = {";", "&&", "||", "&", "\n", ";;"}
_PIPES = {"|", "|&"}
_REDIRECT = re.compile(r"^\d*(<<<|<<|<|>>|>&|>\||>)$")


def _parse(tokens: list, i: int = 0, closer: str = "") -> tuple[list, int]:
    """Tokens from i to the closer (or the end) as a script: a list of pipelines, each a list of Commands."""
    script, pipeline, cmd = [], [], Command()
    expect_target = ""
    def end_cmd():
        nonlocal cmd
        if cmd.argv or cmd.group is not None or cmd.redirects:
            pipeline.append(cmd)
        cmd = Command()
    def end_pipeline():
        nonlocal pipeline
        end_cmd()
        if pipeline:
            script.append(pipeline)
        pipeline = []
    while i < len(tokens):
        t = tokens[i]
        if t in ("(", "{") and not cmd.argv:
            inner, i = _parse(tokens, i + 1, ")" if t == "(" else "}")
            cmd.group = inner
            i -= 1                                  # the loop steps past the token after the group
        elif t == closer or (closer and t == ")" and closer == ")"):
            end_pipeline()
            return script, i + 1
        elif t == "}" and not closer:
            pass
        elif t in _SEQUENCE:
            end_pipeline()
        elif t in _PIPES:
            end_cmd()
            while i + 1 < len(tokens) and tokens[i + 1] == "\n":
                i += 1
        elif _REDIRECT.match(t):
            expect_target = t
        elif t in ("{", "}") and not cmd.argv:
            pass
        elif expect_target:
            cmd.redirects.append((expect_target, t))
            expect_target = ""
        else:
            cmd.argv.append(t)
        i += 1
    end_pipeline()
    return script, i


def parse(text: str) -> tuple[list, list]:
    """(script, substitutions) of a command line. script: a list of pipelines; each pipeline a list of Commands."""
    text = re.sub(r"\\\r?\n", " ", str(text or ""))
    text = re.sub(r"\$\{IFS\}|\$IFS", " ", text)
    subs: list = []
    script, _ = _parse(_tokens(_extract(text, subs)))
    return script, subs


# ---- what a command is -----------------------------------------------------------------------------------------

def _is_assignment(w: str) -> bool:
    return bool(re.match(r"^[A-Za-z_]\w*=", w))


def effective(argv: list) -> list:
    """The command the words run: leading assignments, and runner programs with their options and numbers, dropped
    (`env -i sh`, `nohup bash`, `timeout 5 xargs -0 sh -c`)."""
    a = [w for w in argv]
    while a and _is_assignment(a[0]):
        a.pop(0)
    while a and _base(a[0]) in RUNNERS:
        a.pop(0)
        while a and (a[0].startswith("-") or _is_assignment(a[0]) or re.fullmatch(r"[\d.]+[smhd]?", a[0])):
            a.pop(0)
    return a


def _is_shell(prog: str) -> bool:
    """A shell: one /etc/shells lists, or the shell's own eval and source."""
    return _base(prog) in shells() or prog in SHELL_EVAL


def is_interpreter(prog: str) -> bool:
    b = _base(prog)
    return prog in SHELL_EVAL or b in SHELL_EVAL or b in interpreters()


def _operands(argv: list) -> list:
    """The words after the program that are not options (an option's own value is not told apart: only used to ask
    whether any file operand exists)."""
    out = []
    for w in argv[1:]:
        if w == "--":
            continue
        if w.startswith("-") and w not in STDIN_OPERANDS:
            continue
        out.append(w)
    return out


def reads_program_from_stdin(argv: list) -> bool:
    """The command is an interpreter that takes its program from its input: no file to read and no code of its own
    (`sh`, `bash -s`, `python3 -`, `source /dev/stdin`)."""
    a = effective(argv)
    if not a:
        return False
    prog = a[0]
    if prog.startswith("$"):
        return True                               # an unresolved program name, fed a download: unknown, so no
    if not is_interpreter(prog):
        return False
    flags = [w for w in a[1:] if w.startswith("-") and not w.startswith("--") and w not in STDIN_OPERANDS]
    if _is_shell(prog):
        if any("s" in w[1:] for w in flags):
            return True                                # a shell told to read its commands from its input
        if any("c" in w[1:] for w in flags):
            return False                               # its code is the -c string (read on its own)
    elif any(w in CODE_FLAGS or any(f in w[1:] for f in "ceEmp") for w in flags) or "--eval" in a:
        return False
    ops = _operands(a)
    return not ops or ops[0] in STDIN_OPERANDS


def _url_arg(w: str, exists) -> bool:
    if "://" in w:
        s = w.split("=", 1)[-1] if "=" in w.split("://", 1)[0] else w
        try:
            return urlsplit(s).scheme.lower() in NETWORK_SCHEMES
        except ValueError:
            return False
    if re.fullmatch(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?::\d+)?(?:/\S*)?", w):
        return not exists(os.path.expanduser(w))      # a host and a path, and no file on this Mac of that name
    return False


def fetches(cmd: Command, subs: list, exists=os.path.exists, depth: int = 0) -> bool:
    """The command (or anything inside it) fetches from the network."""
    a = effective(cmd.argv)
    if a and (_base(a[0]) in DOWNLOADERS or any(_url_arg(w, exists) for w in a[1:])):
        return True
    if cmd.group is not None and any(fetches(c, subs, exists, depth) for p in cmd.group for c in p):
        return True
    words = cmd.argv + [t for _op, t in cmd.redirects]
    return depth < MAX_DEPTH and any(_sub_fetches(i, subs, exists, depth + 1) for w in words for i in _placeholders(w))


def _placeholders(word: str) -> list:
    return [int(n) for n in _PLACEHOLDER.findall(word)]


def _restore(text: str, subs: list) -> str:
    """The text with its placeholders turned back into the substitutions they stood for."""
    def back(m):
        i = int(m.group(1))
        if i >= len(subs):
            return ""
        kind, body = subs[i]
        return f"{kind}{body}" + ("`" if kind == "`" else ")")
    return _PLACEHOLDER.sub(back, text)


def _sub_fetches(i: int, subs: list, exists, depth: int) -> bool:
    if i >= len(subs) or depth > MAX_DEPTH:
        return False
    kind, body = subs[i]
    script, inner = parse(body)
    return any(fetches(c, inner, exists, depth) for p in script for c in p)


def _written(cmd: Command, subs: list) -> set:
    """Where a fetching command puts its download: redirect targets, -o and -O values, and the file name a URL ends in
    (curl -O, wget)."""
    a = effective(cmd.argv)
    out = {t for op, t in cmd.redirects if op.endswith(">") or op in (">>", ">|")}
    for k, w in enumerate(a):
        if w in ("-o", "-O", "--output", "-P", "--output-document") and k + 1 < len(a):
            out.add(a[k + 1])
        elif w.startswith("--output="):
            out.add(w.split("=", 1)[1])
        elif "://" in w:
            name = os.path.basename(urlsplit(w).path)
            if name:
                out.add(name)
    return {os.path.normpath(os.path.expanduser(p)) for p in out if p and not p.startswith("-") and p != "-"}


def _runs_files(cmd: Command) -> list:
    """The files the command runs: the script an interpreter reads, or the program itself when given by a path."""
    a = effective(cmd.argv)
    if not a:
        return []
    prog = a[0]
    if is_interpreter(prog) and not prog.startswith("$"):
        if any(w in CODE_FLAGS for w in a[1:]):
            return []
        ops = [w for w in _operands(a) if w not in STDIN_OPERANDS]
        return ops[:1]
    return [prog] if "/" in prog or prog.startswith(".") else []


def _resolve(path: str, cwd: str) -> str:
    p = os.path.expanduser(path)
    if os.path.isabs(p):
        return os.path.normpath(p)
    return os.path.normpath(os.path.join(cwd, p)) if cwd else ""


# ---- the check -------------------------------------------------------------------------------------------------

def _chain(argv: list) -> list:
    """The command lists a command line runs, one per program of a runner chain: for `sudo env rm -rf x` the lists
    that start at sudo, at env and at rm."""
    a = [w for w in argv]
    out = []
    while a and _is_assignment(a[0]):
        a.pop(0)
    while a:
        out.append(list(a))
        if _base(a[0]) not in RUNNERS:
            break
        a.pop(0)
        while a and (a[0].startswith("-") or _is_assignment(a[0]) or re.fullmatch(r"[\d.]+[smhd]?", a[0])):
            a.pop(0)
    return out


def _short_flags(a: list) -> str:
    return "".join(w[1:] for w in a[1:] if w.startswith("-") and not w.startswith("--"))


def wipes(a: list) -> str:
    """Why an effective command wipes data or escalates, or ''."""
    if not a:
        return ""
    prog = _base(a[0])
    if prog in ("sudo", "doas"):
        return "runs a command as the administrator"
    if prog == "rm":
        flags = _short_flags(a)
        if (any(c in flags for c in "rR") or "--recursive" in a) and ("f" in flags or "--force" in a):
            return "removes files recursively and by force"
    if prog.startswith("mkfs"):
        return "makes a new file system, which erases a disk"
    if prog == "dd" and any(w.startswith("if=") for w in a[1:]):
        return "copies raw data over a disk"
    if prog == "diskutil" and len(a) > 1 and a[1].lower().startswith(("erase", "partitiondisk", "zerodisk", "randomdisk",
                                                                       "secureerase", "reformat")):
        return "erases a disk"
    if prog == "csrutil" and any(w == "disable" for w in a[1:]):
        return "turns off system integrity protection"
    return ""


_FORK_BOMB = re.compile(r"(\S+?)\(\)\{.*?\1\|\1&")


def check(text: str, *, remote: bool = True, wipe: bool = True, cwd: str = "", exists=os.path.exists,
          is_quarantined=None) -> str:
    """Why this command line must not run, or ''. remote: the remote-script rules (the setting); wipe: the wiping
    rules (always on for typed text)."""
    is_quarantined = is_quarantined or quarantined
    try:
        return _check(str(text or ""), remote, wipe, cwd, exists, is_quarantined, 0)
    except RecursionError:
        return "a command line nested too deeply to read"


def _check(text: str, remote: bool, wipe: bool, cwd: str, exists, is_q, depth: int) -> str:
    if depth > MAX_DEPTH:
        return ""
    if wipe and "(" in text:
        squeezed = re.sub(r"\s+", "", text)
        if "(){" in squeezed and _FORK_BOMB.search(squeezed):
            return "a fork bomb"
    script, subs = parse(text)
    written: set = set()
    for pipeline in script:
        why = _pipeline(pipeline, subs, remote, wipe, cwd, exists, is_q, depth, written)
        if why:
            return why
    for i in range(len(subs)):                       # a substitution's own commands
        why = _check(subs[i][1], remote, wipe, cwd, exists, is_q, depth + 1)
        if why:
            return why
    return ""


def _commands(pipeline: list):
    for c in pipeline:
        yield c
        if c.group is not None:
            for p in c.group:
                yield from _commands(p)


def _pipeline(pipeline, subs, remote, wipe, cwd, exists, is_q, depth, written) -> str:
    first_fetch, last_sink = -1, -1
    for k, cmd in enumerate(pipeline):
        for c in _commands([cmd]):
            why = _command(c, subs, remote, wipe, cwd, exists, is_q, depth, written)
            if why:
                return why
        if remote:
            if first_fetch < 0 and fetches(cmd, subs, exists, depth):
                first_fetch = k
            if reads_program_from_stdin(cmd.argv) or (cmd.group is not None and any(
                    reads_program_from_stdin(x.argv) for p in cmd.group for x in p)):
                last_sink = k
    if remote and first_fetch >= 0 and last_sink > first_fetch:
        return "pipes a download into a shell or an interpreter, which would run a script from the network"
    return ""


def _command(cmd, subs, remote, wipe, cwd, exists, is_q, depth, written) -> str:
    """What is wrong with one command by itself (the pipes between commands are read in _pipeline)."""
    if not cmd.argv:
        return ""
    if wipe:
        why = next((w for w in map(wipes, _chain(cmd.argv)) if w), "")
        if why:
            return why
    if not remote:
        return ""
    a = effective(cmd.argv)
    if not a:
        return ""
    interp = is_interpreter(a[0])
    if interp and any(w in CODE_FLAGS for w in a[1:]):                              # sh -c "curl x | sh"
        k = next((n for n, w in enumerate(a) if w in ("-c", "-e", "-E", "--eval")), -1)
        if 0 <= k < len(a) - 1:
            why = _check(_restore(a[k + 1], subs), remote, wipe, cwd, exists, is_q, depth + 1)
            if why:
                return why
    words = cmd.argv + [t for _op, t in cmd.redirects]
    ids = [i for w in words for i in _placeholders(w)] if subs else []
    if ids and (interp or a[0].startswith("$")) and any(_sub_fetches(i, subs, exists, depth + 1) for i in ids):
        return "runs a script from the network that a substitution brought in"
    if ids and fetches(cmd, subs, exists, depth):
        for i in ids:
            kind, body = subs[i] if i < len(subs) else ("", "")
            if kind == ">(" and _sink_in(body):
                return "runs a script from the network through a process substitution"
    for f in _runs_files(cmd):
        if os.path.normpath(os.path.expanduser(f)) in written:
            return "runs a file that this command line just downloaded"
        path = _resolve(f, cwd)
        if path and is_q(path):
            return "runs a file macOS marked as downloaded (com.apple.quarantine)"
    if fetches(cmd, subs, exists, depth):
        written |= _written(cmd, subs)
    return ""


def _sink_in(body: str) -> bool:
    script, _ = parse(body)
    return any(reads_program_from_stdin(c.argv) for p in script for c in p)
