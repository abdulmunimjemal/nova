"""Nova's action safety rules: allow, ask or block one computer-use action.

The safety gate has two layers, as in Freefall's gate (src/freefall/safety/gate.py):

- check_action(name, inp, ctx), here: the rules and the named-target floor. It
  answers in well under 5 ms, offline, with no model call.
- gate(name, inp, ctx, scorer=...), in gate.py: check_action, then, for an
  action the rules let through that can still change something, a
  model-scored risk check with the offline keyword check as its floor.

Around them, in novakit/safety/: approvals.py (one spoken yes per action),
frames.py (stale-frame refusal for pixel actions), opening.py (safe open
targets), drawing.py (drawing limits and the signature rule), redact.py and
disclosure.py.

`name` is the computer-use action (left_click, type, key, scroll,
left_click_drag, ...), `inp` its input (coordinate, text, ...), and `ctx`
what Nova knows about the screen at that moment:

    front_app     the frontmost app's name ("Google Chrome")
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
                  receives the input (default: from the front app, a remote
                  desktop or virtual machine app means Windows rules too)
    task          optional: the user's words for this task (an action on an
                  unknown target is judged by them)

Policy (the user's rules):
- block: typing into a password field (secure field, a field named like a
  password, PIN or card security code, or while Secure Event Input is on);
  the user types passwords themselves. Clicking a browser's saved-password
  autofill is allowed. Also block shell text that wipes disks or runs a
  script from the network (Freefall's deny rules).
- ask: what sends, submits, posts, deletes, pays, buys, transfers, signs in
  or changes security, account or system settings: a click on a button
  named so (or any button but Cancel in a dialog that says so), Return
  where it sends (chat and mail apps, a message box on a web page), send
  shortcuts, Finder delete shortcuts, quitting an app, closing any window
  or tab, a drop on the Trash, typing a command that starts another agent,
  drawing on a signature, and whatever the risk check rates high.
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
import re
import sys
import time
import unicodedata

from novakit.safety import opening

# ---- From freefall/decide/local.py: risk words in nine languages ----

# Irreversible, high-risk actions only: sending (a form submit sends what was
# typed), deleting, paying, credentials (signing in sends them), leaving a
# list or a plan. Each word with the forms an instruction or a button uses
# (the -s, -ing and noun forms: "deleting", "sending", "payments",
# "passwords"), spelled out so a longer word that merely starts the same way
# ("postcard", "payload", "deleterious", "spending") never matches. Past
# participles stay out: they name folders and states ("Deleted Items",
# "Paid"), not actions ("sent" and "trash" were already listed).
RISKY = re.compile(
    r"\b(send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
    r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|"
    r"eras(?:e|es|ing|ure)|trash(?:es|ing)?|empty(?:ing)?\s+(?:the\s+)?trash|permanently|"
    r"uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|"
    r"payments?|checkout|plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|"
    r"wires?|passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
    r"unsubscrib(?:e|es|ing)|sign(?:s|ing)?[\s-]*in|log(?:s|ging)?[\s-]*in|logins?|resend(?:s|ing)?|"
    r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order)|"
    r"(?:audio|video|voice|phone)\s+call(?:s|ing)?|call(?:s|ing)?\s+(?:back|now)|start(?:s|ing)?\s+(?:a\s+)?(?:call|meeting)|"
    r"meet\s+now|dial(?:s|ing|ling)?|join(?:s|ing)?(?:\s+(?:the\s+|a\s+)?(?:call|meeting))?)\b",
    re.I,
)
# Button names that back out of a dialog. A button in a dialog whose text is
# risky ("Delete Report 12? This cannot be undone.") asks unless it is one of
# these; a name that is itself risky ("Cancel subscription") still asks.
BACKS_OUT = re.compile(
    r"^(cancel|no|not now|don['’]?t\b.*|keep\b.*|close|back|dismiss|never mind|"
    r"cancelar|cerrar|no|annuler|fermer|non|abbrechen|schließen|nein|fechar|não|"
    r"отмена|отменить|закрыть|нет|إلغاء|الغاء|إغلاق|اغلاق|لا|रद्द करें|रद्द|बंद करें|नहीं|"
    r"取消|关闭|關閉|否|キャンセル|閉じる|いいえ|취소|닫기|아니요|아니오)$",
    re.I,
)
# Changes that are not irreversible: the offline check scores them half way,
# below the 0.6 that asks (Freefall decide/local.py MILD).
MILD = re.compile(r"\b(save|download|install|accept|allow|share|invite|reply|forward|close|quit)\b", re.I)

# The same two lists in the languages the docs cover (es, fr, de, pt, ru with
# word boundaries; ar, hi, zh, ja, ko as plain substrings, since their words
# are not split by \b). More risk words only ever ask for more confirmations.
_RISKY_WORDS = (
    "envía|enviar|envia|manda|mandar|borra|borrar|elimina|eliminar|compra|comprar|paga|pagar|publica|publicar|"
    "transfiere|transferir|suprimir|pago|contraseña|iniciar sesión|darse de baja|darme de baja|"
    "cancelar (?:la )?suscripción|realizar pedido|enviando|envío|envíos|eliminando|eliminación|borrando|"
    "pagando|pagos|comprando|contraseñas|suprime|suprimiendo|"  # es
    "envoie|envoyer|supprime|supprimer|efface|effacer|achète|acheter|paie|paye|payer|publie|publier|transfère|"
    "transférer|virement|soumettre|retirer|paiement|mot de passe|se connecter|connexion|se désabonner|"
    "désabonner|se désinscrire|désinscrire|commander|valider la commande|envoyez|envoyant|envoi|supprimez|"
    "supprimant|suppression|payez|payant|paiements|achetez|achat|effacez|publiez|soumettez|mots de passe|"
    "connectez-vous|désabonnez-vous|"  # fr
    "sende|senden|schick|schicke|schicken|lösche|löschen|kaufe|kaufen|bezahle|bezahlen|zahle|zahlen|"
    "veröffentliche|veröffentlichen|überweise|überweisen|absenden|abschicken|einreichen|entfernen|"
    "zahlung|passwort|kennwort|anmelden|einloggen|abbestellen|bestellen|zahlungspflichtig bestellen|"
    "sendet|versenden|versende|verschicken|löscht|löschung|kauft|kauf|bezahlung|zahlungen|passwörter|"
    "kennwörter|entferne|anmeldung|"  # de
    "envie|apague|apagar|exclua|excluir|compre|pague|publique|transfira|senha|pagamento|"
    "finalizar compra|cancelar inscrição|enviando|envio|excluindo|exclusão|apagando|pagando|pagamentos|"
    "comprando|senhas|remover|removendo|"  # pt
    "отправь|отправить|удали|удалить|купи|купить|оплати|оплатить|опубликуй|опубликовать|переведи|перевести|"
    "отправка|удаление|стереть|оплата|пароль|войти|вход|отписаться|заказать|оформить заказ|"
    "отправки|отправляю|отправлять|отправляет|отправьте|удаления|удаляю|удалять|удаляет|удалите|оплаты|"
    "оплачиваю|оплатите|покупка|покупки|купите|пароли|пароля|паролем|войдите|отпишитесь|отписка"  # ru
)
RISKY_I18N = re.compile(rf"\b({_RISKY_WORDS})\b", re.I)
RISKY_I18N_PLAIN = re.compile(
    "أرسل|ارسل|احذف|امسح|اشتر|ادفع|انشر|حذف|إرسال|ارسال|دفع|شراء|نشر|إزالة|ازالة|حوالة|"
    "تحويل الأموال|تحويل الاموال|تحويل المبلغ|تحويل مالي|"
    "كلمة المرور|كلمات المرور|كلمة السر|تسجيل الدخول|إلغاء الاشتراك|الغاء الاشتراك|يرسل|ترسل|"  # ar
    "भेज|हटा|मिटा|डिलीट|खरीद|भुगतान|सबमिट|जमा करें|पासवर्ड|"
    "लॉग इन|लॉगिन|साइन इन|सदस्यता रद्द|अनसब्सक्राइब|ऑर्डर करें|"  # hi
    "发送|删除|购买|付款|支付|发布|转账|提交|登录|登入|密码|退订|取消订阅|下单|移除|清空回收站|清空废纸篓|"
    "發送|刪除|購買|轉帳|密碼|取消訂閱|"  # zh (simplified, traditional)
    "送信|送って|削除|購入|支払|投稿|送金|提出|ログイン|サインイン|パスワード|配信停止|購読解除|登録解除|"
    "注文する|注文を確定|注文確定|消去|"  # ja
    "보내|전송|삭제|구매|결제|게시|송금|제출|로그인|비밀번호|암호(?!화)|구독 취소|구독취소|수신 거부|수신거부|"
    "주문하|주문 확정|지우기|제거|탈퇴|보냈|보낼|삭제하|구입|송신"  # ko
)

# Invisible characters an app (or a page) can put inside a word: zero-width
# space, joiners, word joiner, BOM, soft hyphen, and the other format marks.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]"
)
# Cyrillic and Greek letters drawn like Latin ones: "Ѕеnd" (Cyrillic Ѕ, е)
# reads as Send. Applied to a second copy only, so Russian words still match
# as Russian.
_LOOKALIKES = str.maketrans(
    {
        "а": "a",
        "в": "b",
        "е": "e",
        "ё": "e",
        "з": "3",
        "і": "i",
        "ї": "i",
        "ј": "j",
        "к": "k",
        "м": "m",
        "н": "h",
        "о": "o",
        "р": "p",
        "с": "c",
        "т": "t",
        "у": "y",
        "х": "x",
        "ѕ": "s",
        "ԁ": "d",
        "ԛ": "q",
        "ԝ": "w",
        "һ": "h",
        "ӏ": "l",
        "α": "a",
        "β": "b",
        "ε": "e",
        "η": "n",
        "ι": "i",
        "κ": "k",
        "ν": "v",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "υ": "u",
        "χ": "x",
        "ϲ": "c",
        "ϳ": "j",
    }
)


def normalize(text: str) -> str:
    """The text as a reader sees it: compatibility forms folded (fullwidth
    Ｓｅｎｄ, math 𝐒𝐞𝐧𝐝 and ligatures become Send; decomposed accents are
    composed), case folded (Paßwort becomes passwort) and invisible
    characters dropped."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def strip_marks(text: str) -> str:
    """The text without combining marks: "submi̇t" (casefolded Turkish İ,
    i plus a combining dot) reads as submit."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if unicodedata.category(c) != "Mn"))


# Accented words that say something safe but read as a risk word once their
# marks are stripped: "pagó" (paid) is not "pago" (payment). Left out of the
# stripped copy only.
_MARKED_SAFE = re.compile(r"\bpagó\b")


def readings(text: str) -> list[str]:
    """`text` the four ways `risky` reads it: normalized, without combining
    marks, and both with Cyrillic and Greek lookalike letters taken as Latin."""
    n = normalize(text)
    s = strip_marks(n)
    return [n, s, n.translate(_LOOKALIKES), s.translate(_LOOKALIKES)]


def _match(text: str) -> bool:
    return bool(RISKY.search(text) or RISKY_I18N.search(text) or RISKY_I18N_PLAIN.search(text))


def risky(text: str) -> bool:
    """A risk word in `text`, after `normalize`, read four ways: as is,
    without combining marks (SUBMİT), and both with Cyrillic and Greek
    lookalike letters taken as the Latin ones they imitate. The marks are
    stripped from a copy only: the accented words in the lists (eliminación)
    and Devanagari vowel signs need them.

    An underscore is read as a space: it is a word character, so the word
    boundary never found the word in an accessibility id such as
    `send_button`, the only name an unlabelled icon button has."""
    n = normalize(text).replace("_", " ")
    for t in (n, strip_marks(_MARKED_SAFE.sub(" ", n))):
        if _match(t) or _match(t.translate(_LOOKALIKES)):
            return True
    return False


# ---- From freefall/safety/gate.py: shell deny rules, combos, typed text ----

# Running a script straight from the network, however it is spelled:
# - piped into a shell later on the same line (`curl x | sh`, `| /bin/bash`,
#   `| tee f | sh`), also behind a wrapper (`| env -i sh`, `| xargs sh`,
#   `| nohup bash`, `| (sh)`, `| $SHELL`) or through output process
#   substitution (`curl x > >(sh)`, `curl -o >(bash) x`);
# - handed to a shell, eval or source through $(...), `...`, <(...) or zsh's
#   =(...), wherever the fetch sits inside it (`sh -c "$(curl x)"`,
#   `sh -c "$(echo; curl x)"`, `bash <(exec curl x)`, `zsh =(curl x)`).
# The shell name ends at a word boundary, so checking a download
# (`curl x | shasum`) is not denied. The pipe scan stops at a line break, so
# prose or a Markdown table that mentions curl and bash on different lines is
# not denied (a trailing `\` continues the line: normalize_for_deny joins it),
# and an empty pipe segment (`| curl | 8.4 | | bash |`, a one-line table) is
# not a pipe into bash.
# Cost: the pipe scan stops at the next curl/wget (whose own match covers the
# rest), and the substitution scan stops at the next shell word and skips
# whole $(...) groups, so text is not rescanned from many starts. The
# whitespace after the pipe is possessive (`\s*+`, Python 3.11+): the target
# never starts with whitespace, so giving some back cannot help, and without
# it `curl x | ` plus 1,991 spaces tried every split between this `\s*` and
# the target's own, about 0.7 s (now under 1 ms). The slowest input found
# (`sh$(` repeated, every group left open) takes about 10-12 ms at the
# 2,000-character `type` cap (Apple M-series, Python 3.11 and 3.13).
_SHELL = r"(?:(?:ba|z|da|k|a|c|tc|mk|ya)?sh|fish)\b"
_FETCH = r"\b(?:curl|wget)\b"
# Programs that run the command after them: `| env -i sh`, `| xargs -0 sh -c`.
_WRAP = (
    r"(?:env|command|exec|nohup|xargs|busybox|nice|setsid|time|stdbuf|timeout|sudo|doas|"
    r"caffeinate|unbuffer)"
)
_PIPE = r"(?<!\|)(?<!\|\s)\|(?!\|)&?"
# The path before a wrapper or shell: anything up to its last /, except
# whitespace and shell operators (`~/sh`, `a@b/sh`, `$HOME/bin/bash`, a soft
# hyphen inside a directory name).
_PATH = r"[^\s|;&()<>`]*/"
_TARGET = (
    rf"[({{]?\s*(?:(?:{_PATH})?{_WRAP}\b[^|;&()\r\n]*?\s)?"
    rf"(?:(?:{_PATH})?{_SHELL}|\$\{{?SHELL\b)"
)
_OPEN = r"(?:\$\(|<\(|(?<![\w\]])=\(|`)"
_STARTER = rf"(?:\b{_SHELL}|\beval\b|\bsource\b|(?:^|(?<=[\s;&|(]))\.(?=\s))"
# Between the shell word and the substitution: no ; & | or line break outside
# a $(...) group, and no second shell word (its own match starts there).
_BETWEEN = (
    rf"(?:(?!{_OPEN}|{_STARTER})[^;&|\r\n]"
    r"|(?:\$\(|<\(|(?<![\w\]])=\()[^)]*+\)|`[^`]*+`)*?"
)
_REMOTE_SCRIPT = (
    rf"{_FETCH}(?:(?!{_FETCH})[^\r\n])*?(?:{_PIPE}|>\()\s*+{_TARGET}"
    rf"|{_STARTER}{_BETWEEN}{_OPEN}[^)`]*?{_FETCH}"
)
DENY_TEXT = re.compile(
    r"(rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|\bsudo\b|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{|"
    rf"{_REMOTE_SCRIPT}|\bdiskutil\s+erase|csrutil\s+disable)",
    re.I | re.M,
)

LINE_BREAKS = frozenset("\n\r\x03\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
# The same set inside a regex character class.
_BREAKS = "".join(re.escape(ch) for ch in sorted(LINE_BREAKS))

# Quitting an app and closing a window or tab can lose unsaved work and
# whatever the window held, and the model cannot see what that is: these ask
# at any risk score, like deleting, and also with confirmations off (the
# switch is not meant to allow losing unsaved work). A chord that contains
# one asks too (cmd+shift+q logs out, cmd+option+w closes every window).
CLOSE_COMBOS = [{"cmd", "q"}, {"cmd", "w"}]

def normalize_for_deny(text: str) -> str:
    """Undo shell obfuscation for the deny check only; the typed text is unchanged."""
    out = re.sub(r"\$\{IFS\}|\$IFS", " ", text)
    # A backslash before a line break continues the command on the next line.
    out = re.sub(r"\\\r?\n", " ", out)
    # Quotes inside or around a bare word vanish in the shell: ba''sh,
    # b"a"sh, 'sh' and $'curl' run bash, sh and curl.
    out = re.sub(r"\$'([\w./-]*)'", r"\1", out)
    out = re.sub(r"""(['"])([\w./-]*)\1""", r"\2", out)
    # The shell drops a backslash before a letter or digit: s\udo runs sudo.
    return re.sub(r"\\(?=[A-Za-z0-9])", "", out)


# Move to Trash, Empty Trash, delete immediately: deleting files.
CONFIRM_COMBOS = [
    {"cmd", "delete"},
    {"cmd", "shift", "delete"},
    {"cmd", "option", "delete"},
]
# Send shortcuts: Cmd+Return sends in Mail replies, Messages, Slack, Gmail and
# Outlook; Cmd+Shift+D is Mail's Send. Windows and Linux: Ctrl+Enter (Outlook,
# Gmail, Teams) and Alt+S (Outlook).
SEND_COMBOS = [{"cmd", "return"}, {"cmd", "shift", "d"}]
WINDOWS_SEND_COMBOS = [{"control", "return"}, {"option", "s"}]

def leaves_field_at(text: str) -> int:
    """Where typed text can first move focus out of the field, or -1: Tab,
    backtab (U+0019), Escape and every other control character but a line
    break (a line break presses the focused element; it is checked apart)."""
    for i, ch in enumerate(text):
        if ch not in LINE_BREAKS and unicodedata.category(ch) == "Cc":
            return i
    return -1


def _tab_then_press(text: str) -> bool:
    i = leaves_field_at(text)
    return i >= 0 and (" " in text[i:] or has_line_break(text[i:]))


def has_line_break(text: str) -> bool:
    return any(ch in LINE_BREAKS for ch in text)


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

# Typing a command that starts another agent (Freefall public #63: the model
# retyped a `freefall run --live --yes-live ...` it saw on screen into a
# terminal and pressed Return). Such a command asks; one that also turns the
# new agent's checks off is refused. The CLI accepts flag prefixes, so
# `--yes` is --yes-live and `--no-c` is --no-confirm. This sees a command
# typed in one go only: not history recall, an alias, or a command typed in
# pieces. Nova's own launcher (`nova start`, `nova restart`) counts too.
_FREEFALL_AGENT = re.compile(
    rf"""(?:\A|(?<=[\s;&|(`'"{_BREAKS}]))
        (?:
            (?:[\w.~:%$-]*[\\/])*(?:python[\d.]*|py)(?:\.exe)?['"]?(?:\s+-[\w.]+)*
            \s+-m\s+(?:freefall|nova)(?:\.cli)?
          | (?:(?:uvx|pipx\s+run|uv\s+(?:tool\s+)?run)\s+)?
            (?:['"][^'"{_BREAKS}]*[\\/]|(?:[\w.~:%$-]*[\\/])*)(?:freefall|nova)(?:-client)?(?:\.exe)?['"]?
        )
        \s+(?:run|serve|connect|mcp|start|restart)\b""",
    re.I | re.X,
)
_COMMAND_LEAD = frozenset(" \t'\"(`")  # skipped back over before a command start (with any \s)
_COMMAND_END = re.compile(rf"[;&|`){_BREAKS}]")
# Separators inside quotes (a task text "open Notes (or Pages); then") do not
# end the command; a line break does.
_QUOTED = re.compile(rf"""'[^'{_BREAKS}]*'|"[^"{_BREAKS}]*\"""")
# --yes-live, --no-confirm and their prefixes; connect's --confirmations off
# and --confirm yes (a headless client then says yes to every confirmation).
_CHECKS_OFF = re.compile(
    r"""(?<!\S)(?:--y[\w-]*|--no-c[\w-]*|--confirmations(?:\s+|=)['"]?off\b|--confirm(?:\s+|=)['"]?yes\b)""",
    re.I,
)
# Other coding and computer agents typed into a terminal (Nova addition: the
# same risk as Freefall's own CLI). Lower case only and only in a terminal,
# so a chat line that starts with "Claude" is not read as a command.
_OTHER_AGENT = re.compile(
    r"(?:\A|(?<=[\s;&|(`'\"]))(?:[\w.~/-]*/)?"
    r"(?:claude|codex|aider|gemini|opencode|goose|hermes|cursor-agent|amp|qwen|crush|openhands|interpreter)"
    r"(?=[\s;&|)`]|\Z)"
)
_AGENT_CHECKS_OFF = re.compile(
    r"(?<!\S)(?:--dangerously[\w-]*|--yolo|--full-auto|--yes-always|--auto-approve[\w-]*|--approval-mode[= ]+yolo|"
    r"--permission-mode[= ]+bypass\w*|-y)(?=\s|\Z)"
)


def at_command_position(text: str, start: int) -> bool:
    """Whether a shell starts a new command at text[start]: the start of the
    text or of a line (any of LINE_BREAKS: each types as Return), or after
    ; & | $(, also opening a subshell or backtick substitution there.
    Mid-sentence Markdown code and prose are not. Linear: one step back per
    skipped character."""
    j = start
    while j > 0 and (text[j - 1] in _COMMAND_LEAD or text[j - 1].isspace()):
        j -= 1
    if j == 0 or text[j - 1] in ";&|" or text[j - 1] in LINE_BREAKS:
        return True
    if text[j - 1] == "$" and text[j : j + 1] == "(":
        return True
    return any(ch in LINE_BREAKS for ch in text[j:start])


# A backslash before any character that types as Return continues the command
# on the next line, so the command is read as one line.
_CONTINUATION = re.compile(rf"\\[{_BREAKS}]")


def starts_freefall_agent(text: str) -> str | None:
    """'deny' when the text runs a Freefall (or Nova) agent with its checks
    off, 'confirm' when it runs one at all, else None."""
    found = None
    for t in dict.fromkeys(_CONTINUATION.sub("", v) for v in (text, normalize_for_deny(text))):
        masked = _QUOTED.sub(lambda q: re.sub(r"[;&|`)]", " ", q.group()), t)
        for m in _FREEFALL_AGENT.finditer(t):
            end = _COMMAND_END.search(masked, m.end())
            args = t[m.end() : end.start() if end else len(t)]
            if at_command_position(t, m.start()) and _CHECKS_OFF.search(args):
                return "deny"
            found = "confirm"
    return found


def starts_agent(text: str, terminal: bool = False) -> str | None:
    """starts_freefall_agent, plus other agent CLIs typed at a command
    position in a terminal: 'deny' with their checks off, else 'confirm'."""
    found = starts_freefall_agent(text)
    if found == "deny" or not terminal:
        return found
    for t in dict.fromkeys(_CONTINUATION.sub("", v) for v in (text, normalize_for_deny(text))):
        masked = _QUOTED.sub(lambda q: re.sub(r"[;&|`)]", " ", q.group()), t)
        for m in _OTHER_AGENT.finditer(t):
            if not at_command_position(t, m.start()):
                continue
            end = _COMMAND_END.search(masked, m.end())
            if _AGENT_CHECKS_OFF.search(t[m.end() : end.start() if end else len(t)]):
                return "deny"
            found = "confirm"
    return found


# Windows: Shift+Delete deletes files without the Recycle Bin. Locking and
# Run do not ask; closing does (CLOSE_COMBOS).
WINDOWS_CONFIRM_COMBOS = [{"shift", "forwarddelete"}]
# Windows and Linux: Alt+F4 closes the window or app, Ctrl+F4 and Ctrl+W close
# a tab or document, Ctrl+Q quits (Linux apps, Firefox, Chrome).
WINDOWS_CLOSE_COMBOS = [{"option", "f4"}, {"control", "f4"}, {"control", "w"}, {"control", "q"}]
CLOSE_REASON = "quits or closes"
# Keys that act on whatever has keyboard focus: Space and Return press a
# focused button.
FOCUS_KEYS = {"return", "space"}
SAFE_KEYS = {"up", "down", "left", "right", "tab", "escape", "pageup", "pagedown", "home", "end"}
MODIFIER_KEYS = {"cmd", "control", "option", "shift", "fn"}
CHORD_MODIFIERS = {"cmd", "control", "option"}
# Navigation / clipboard / view combos that cannot send, delete or buy anything.
SAFE_COMBOS = [
    {"cmd", "l"}, {"cmd", "t"}, {"cmd", "f"}, {"cmd", "c"}, {"cmd", "a"}, {"cmd", "z"}, {"cmd", "space"},
    {"cmd", "tab"}, {"cmd", "shift", "t"}, {"cmd", "r"}, {"cmd", "["}, {"cmd", "]"}, {"cmd", "="}, {"cmd", "+"},
    {"cmd", "-"}, {"shift", "tab"}, {"cmd", "shift", "tab"}, {"control", "tab"}, {"control", "shift", "tab"},
]
# Windows and Linux use these (ctrl is "control", alt "option", the Windows
# or Super key "cmd").
WINDOWS_SAFE_COMBOS = [{"control", key} for key in ("l", "t", "f", "c", "a", "z", "r", "tab", "=", "+", "-")] + [
    {"shift", "tab"}, {"option", "tab"}, {"control", "shift", "tab"}, {"control", "shift", "t"},
]
# Apps that pass the keyboard on to another computer: a remote desktop or a
# virtual machine. What is typed there runs on Windows (or Linux), so the
# Windows and Linux rules apply as well as the Mac ones.
REMOTE_WINDOWS_APPS = re.compile(
    r"^(windows app|microsoft remote desktop|remote desktop connection|parallels desktop|vmware fusion|"
    r"vmware horizon client|omnissa horizon client|citrix workspace|citrix viewer)$",
    re.I,
)
REMOTE_LINUX_APPS = re.compile(r"^(utm|virtualbox|virtualbox vm|multipass|orbstack)$", re.I)


def platform_of(ctx: dict) -> str:
    """The system that receives the input: ctx platform, else from the front app."""
    p = str(ctx.get("platform") or "").lower()
    if p in ("macos", "windows", "linux"):
        return p
    app = str(ctx.get("front_app") or "").strip()
    if REMOTE_WINDOWS_APPS.match(app):
        return "windows"
    if REMOTE_LINUX_APPS.match(app):
        return "linux"
    return "macos"


def combos_for(platform: str) -> dict:
    """The combo lists for the platform; a PC gets the Mac lists too (a Mac
    keyboard into a remote PC), so nothing the Mac rules ask about is lost."""
    if platform == "macos":
        return {"confirm": CONFIRM_COMBOS, "close": CLOSE_COMBOS, "send": SEND_COMBOS, "safe": SAFE_COMBOS}
    return {
        "confirm": CONFIRM_COMBOS + WINDOWS_CONFIRM_COMBOS,
        "close": CLOSE_COMBOS + WINDOWS_CLOSE_COMBOS,
        "send": SEND_COMBOS + WINDOWS_SEND_COMBOS,
        "safe": WINDOWS_SAFE_COMBOS,
    }


def typed_key(ch: str) -> str:
    """The key a typed character goes down as, for chords under held keys."""
    if ch in LINE_BREAKS:
        return "return"
    return {" ": "space", "\t": "tab"}.get(ch, ch.lower())


def held_keys(ctx: dict) -> set[str]:
    """Keys held down (not the mouse button), named as the rules name them."""
    held = ctx.get("held") or ()
    out = set()
    for k in held if isinstance(held, (set, list, tuple, frozenset)) else ():
        out |= keys_of(str(k))
    return out - {"mouse"}


# ---- From freefall/safety/gate.py: the fast path and sensitive field names ----

# Pressing an ordinary text field only moves focus, and one plain line typed
# into it cannot send, delete or pay: Return, a send shortcut or a button
# press does that, and those are checked on their own. So those two skip the
# risk check. AXTextArea is left out (documents, terminals, code editors), and
# so is AXComboBox (a select-style combo box picks an option from one letter).
FAST_INPUT_ROLES = {"AXTextField", "AXSearchField"}
# Names of fields that take credentials, payment, identity or recovery
# details, in the nine scripts the lists cover. Matched as substrings of every
# `readings()` copy of every name, so a compound like Kartennummer or
# Bestätigungscode matches its stem. Broad on purpose: a false match only
# costs one risk check.
_SENSITIVE_LATIN = (
    # password, user name, sign-in, email, account
    "pass|pwd|kennw|wachtw|hasł|hasl|contrase|senha|mot de passe|mdp|parola|"
    "user|benutzer|utilisateur|usuari|utilizador|utente|gebruiker|użytkown|uzytkown|nutzer|"
    "login|log in|logon|sign in|signin|anmeld|einlogg|identifiant|connexion|inloggen|accedi|"
    "mail|courriel|correo|account|konto|compte|cuenta|conta|conto|rekening|"
    # card, card security code, bank
    "card|karte|karten|carte|tarjeta|cartão|cartao|carta|kaart|karta|karty|"
    "cvv|cvc|csc|cvn|cid|cryptogramme|prüfziffer|pruefziffer|iban|swift|routing|sort code|bank|"
    # codes: OTP, verification, security
    "code|codice|código|codigo|kod|otp|one-time|one time|einmal|"
    "verif|bestätig|bestatig|vérif|weryfik|controll|"
    "secur|sécur|segur|sicher|sicur|beveilig|bezpiecz|"
    "token|secret|geheim|segredo|secreto|private|privat|privé|privad|"
    # crypto wallet recovery
    "seed|recover|recuper|récupér|wiederherst|herstel|odzysk|ripristin|phrase|mnemonic|wallet|"
    # card expiry and holder
    "expir|ablauf|gültig|gultig|verval|vencim|caducid|validade|scadenz|ważno|wazno|"
    "valid thru|valid until|mm/yy|mm / yy|mm/aa|mm/jj|"
    "holder|inhaber|titulaire|titular|titolare|kaarthouder|posiadacz|"
    # digit and OTP-style boxes
    "digit|ziffer|chiffre|dígito|digito|cifra|cijfer|cyfr|"
    # phone, address, identity, numbers
    "phone|telefon|téléphone|teléfono|telefone|telefoon|mobil|handy|cell|"
    "address|adress|adresse|direcci|endereç|endereco|indirizz|adres|"
    "birth|geburt|naissance|nacimiento|nascimento|urodz|"
    "passport|passeport|pasaporte|reisepass|paszport|"
    "social security|ssn|steuer|fiscal|tax|nif|cpf|dni|pesel|"
    "number|nummer|numéro|número|numero|numer|"
    # payment
    "credit|crédit|crédito|kredit|debit|débit|billing|payment|zahlung|paiement|pago|pagamento|pagament|płatn|platn|"
    "auth|2fa|mfa|two-factor|two factor|"
    # more Latin-script languages: password (es clave, tr şifre, id sandi,
    # sv lösenord, fi salasana, cs/sk heslo, hu jelszó, vi mật khẩu), card
    # (tr kart, id kartu, vi thẻ), German bank code (BLZ), security
    # questions (maiden name, answer, respuesta, Antwort, réponse)
    "clave|sifre|şifre|sandi|losenord|lösenord|salasana|heslo|jelsz|mat khau|mật khẩu|"
    "kart|kartu|thẻ|blz|maiden|answer|respuesta|antwort|reponse|réponse"
)
_SENSITIVE_OTHER = (
    # ru
    "карт|код|пароль|парол|пин|пошт|пользоват|логин|учетн|учётн|почт|счет|счёт|банк|телефон|адрес|номер|"
    "подтвержд|провер|безопасн|срок|действ|держател|владел|восстанов|фраз|секрет|ключ|оплат|платеж|платёж|"
    # ar
    "بطاق|رمز|كود|كلمة المرور|كلمة السر|مستخدم|حساب|بريد|هاتف|جوال|عنوان|رقم|تحقق|أمان|امان|انتهاء|"
    "صلاحية|حامل|سري|استرداد|استعادة|عبارة|مفتاح|دفع|"
    # hi
    "कार्ड|कोड|पासवर्ड|उपयोगकर्ता|यूज़र|यूजर|पिन|खाता|ईमेल|फ़ोन|फोन|मोबाइल|पता|नंबर|संख्या|सत्यापन|"
    "सुरक्षा|समाप्ति|धारक|ओटीपी|पुनर्प्राप्ति|वाक्यांश|"
    # zh (simplified, traditional)
    "卡|码|碼|密|用户|用戶|帐|账|帳|户|戶|邮|郵|电话|電話|手机|手機|地址|号|號|验证|驗證|安全|"
    "有效期|持卡|助记|助記|恢复|恢復|私钥|私鑰|支付|"
    # ja
    "カード|コード|パスワード|ユーザ|暗証|口座|メール|携帯|住所|番号|認証|確認|セキュリティ|有効期限|"
    "名義|秘密|復元|リカバリ|シード|フレーズ|"
    # ko
    "카드|코드|비밀번호|암호|사용자|아이디|계좌|이메일|메일|전화|휴대|주소|번호|인증|확인|보안|유효|만료|"
    "소유자|명의|복구|시드|문구|비밀"
)
SENSITIVE_FIELD = re.compile(rf"{_SENSITIVE_LATIN}|{_SENSITIVE_OTHER}|\b(pin|key|keys|id|ids|dob|otp)\b")
# Scripts of the languages the word lists cover. A name in any other script
# (Greek, Thai, Hebrew ...) is not understood, so it takes the normal path.
_KNOWN_SCRIPTS = ("LATIN", "CYRILLIC", "ARABIC", "DEVANAGARI", "CJK", "HIRAGANA", "KATAKANA", "HANGUL")


def fast_name_ok(text: str) -> bool:
    """True only for a field name the fast path understands and that names
    nothing sensitive. Fails closed: digits (OTP boxes such as "Digit 1"),
    fewer than two letters, letters from a script the lists do not cover,
    Latin mixed with Cyrillic (Сard with a Cyrillic С), a risk word or a
    sensitive stem in any reading."""
    n = normalize(text)
    letters = [ch for ch in n if ch.isalpha()]
    if len(letters) < 2 or any(unicodedata.category(ch) == "Nd" for ch in n):
        return False
    scripts = set()
    for ch in letters:
        name = unicodedata.name(ch, "")
        script = next((s for s in _KNOWN_SCRIPTS if name.startswith(s)), None)
        if script is None:
            return False
        scripts.add(script)
    if "LATIN" in scripts and "CYRILLIC" in scripts:
        return False
    if risky(text):
        return False
    return not any(SENSITIVE_FIELD.search(r) for r in readings(text))


def sensitive_name(text: str) -> bool:
    """A field name that takes credentials, payment, identity or recovery
    details, in any of the nine scripts."""
    return bool(text) and any(SENSITIVE_FIELD.search(r) for r in readings(text))


def plain_line(text: str) -> bool:
    """One line of plain text: no line break, no control character (Tab,
    Escape, backtab ...) and no format character (zero-width, bidi)."""
    return not has_line_break(text) and not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in text)


# ---- Element names, dialogs and ancestors (Freefall commands.py, ElementContext.swift) ----

NAME_KEYS = ("title", "description", "label", "placeholder", "value_hint", "help", "identifier")


def own_name(el: dict | None) -> str:
    """The element's visible name: title, description, label, placeholder, help, id."""
    for k in NAME_KEYS:
        v = (el or {}).get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


ANCESTOR_MAX_WORDS = 6     # "Send message" names a button; "Shapes Try ... Share Library ..." is a whole toolbar
CONTROL_MAX_WORDS = 8      # "Delete selected" names what a click does; a whole message preview is what it opens


def element_names(el: dict | None) -> list[str]:
    """Every name the element goes by, for the floor: all of its own names,
    and its nearest named ancestor when it has none of its own."""
    el = el or {}
    out = [v.strip() for k in NAME_KEYS if isinstance(v := el.get(k), str) and v.strip()]
    if not out and isinstance(a := el.get("ancestor"), str) and a.strip() and len(a.split()) <= ANCESTOR_MAX_WORDS:
        out.append(a.strip())          # an icon inside a labelled button; a long ancestor is a container's text
    return out


def element_dialog(el: dict | None) -> str:
    """The title and text of the dialog, sheet or alert the element sits in, or ""."""
    d = (el or {}).get("dialog")
    return d.strip() if isinstance(d, str) else ""


def describe(el: dict | None) -> str:
    """`AXButton "Send"`; an unnamed element by its nearest named ancestor
    (`AXButton in "Message actions"`); with the dialog it sits in. Untrusted
    app text, names capped."""
    if not el:
        return ""
    role = str(el.get("role") or "element")
    name = own_name(el)
    if name:
        out = f'{role} "{name[:80]}"'
    elif isinstance(el.get("ancestor"), str) and el["ancestor"].strip():
        out = f'{role} in "{el["ancestor"].strip()[:80]}"'
    else:
        out = role
    d = element_dialog(el)
    return out + (f' in dialog "{d[:200]}"' if d else "")


def backs_out(name: str) -> bool:
    """A button name that backs out of a dialog (Cancel, No, Keep ...), and is not itself risky."""
    n = normalize(name or "").strip()
    return bool(n) and bool(BACKS_OUT.match(n)) and not risky(name)


def floor(target: dict | None) -> str:
    """Why an action on `target` asks whatever the score, or "": a target
    whose own names are a risky word (button "Delete selected", an icon
    button with id "send_button"), or a control in a dialog whose title or
    text is risky (OK under "Delete Report 12?"), unless it backs out."""
    if not target:
        return ""
    if any(risky(n) for n in element_names(target) if len(n.split()) <= CONTROL_MAX_WORDS):
        return f"{describe(target)} can send, delete, pay or sign in"
    d = element_dialog(target)
    if d and risky(d) and not backs_out(own_name(target)):
        return f"{_name(target)} is in a dialog that says {d[:80]!r}"
    return ""


def fast_field(el: dict | None) -> bool:
    """An ordinary named text field the fast path may act on."""
    if not isinstance(el, dict):
        return False
    role = str(el.get("role") or "")
    if role not in FAST_INPUT_ROLES or el.get("secure") or "secure" in f"{role} {el.get('subrole') or ''}".lower():
        return False
    if not own_name(el) or element_dialog(el):
        return False  # unnamed, or in a dialog: the screen decides
    names = element_names(el)
    return bool(names) and all(fast_name_ok(n) for n in names)


# ---- Nova policy ----

READ_ONLY = {"screenshot", "mouse_move", "cursor_position", "wait", "zoom", "scroll", "left_mouse_down"}
CLICKS = {"left_click", "double_click", "triple_click", "middle_click", "right_click"}
TEXT_ACTIONS = {"type"}
KEY_ACTIONS = {"key", "hold_key"}
DROPS = {"left_click_drag", "left_mouse_up"}

# Apps where Return in the text box sends the message.
CHAT_APPS = re.compile(
    r"\b(messages|whatsapp|telegram|signal|slack|discord|microsoft teams|teams|messenger|skype|zoom|"
    r"wechat|line|viber|element|mattermost|rocket\.chat|google chat|beeper)\b",
    re.I,
)
MAIL_APPS = re.compile(r"\b(mail|outlook|spark|airmail|mimestream|superhuman|thunderbird|canary mail)\b", re.I)
BROWSERS = re.compile(r"\b(safari|chrome|chromium|firefox|arc|brave|edge|opera|vivaldi|orion|zen|dia|comet)\b", re.I)
TERMINALS = re.compile(r"\b(terminal|iterm2?|warp|ghostty|kitty|alacritty|wezterm|hyper|tabby)\b", re.I)
SETTINGS_APPS = re.compile(r"^(system settings|system preferences|passwords|keychain access)$", re.I)
# Web pages where Return in a text box sends: chats and social posts.
CHAT_PAGES = re.compile(
    r"\b(whatsapp|messenger|slack|discord|telegram|teams|google chat|chat|messages|inbox|direct|dm|"
    r"linkedin messaging|instagram)\b",
    re.I,
)
# A text box that holds a message: Return (or Cmd+Return) in it sends.
MESSAGE_BOX = re.compile(
    r"\b(message|messages|reply|comment|chat|tweet|post|what'?s happening|write a|type a|send a|compose|"
    r"say something|mensaje|nachricht|رسالة)\b",
    re.I,
)
# Field names that take a password, PIN or card security code: typing there is
# refused even when the app does not mark the field secure.
PASSWORD_FIELD = re.compile(
    r"pass(?:word|wd|code|phrase)|\bpwd\b|\bpin\b|\bcvv\b|\bcvc\b|\bcsc\b|security code|kennwort|passwort|"
    r"wachtwoord|contrase|senha|mot de passe|parola d'ordine|hasło|haslo|пароль|كلمة المرور|كلمة السر|"
    r"पासवर्ड|密码|密碼|パスワード|暗証|비밀번호|şifre|sifre|lösenord|salasana|heslo|jelszó",
    re.I,
)
# A page or pane about account security or settings: buttons and switches there ask.
SECURITY_PAGE = re.compile(
    r"\b(security|privacy|password|passkeys?|two[- ]factor|2fa|mfa|recovery|account settings|"
    r"sessions|devices|sign[- ]in (?:&|and) security|login (?:&|and) security|billing|payment methods?)\b",
    re.I,
)
SETTING_ROLES = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXSlider", "AXSwitch",
    "AXMenuItem", "AXComboBox", "AXIncrementor", "AXToggle",
}
# A saved-password autofill suggestion: a menu row, list row or cell offering
# a saved login. Picking it fills the form; it does not sign in.
AUTOFILL_ROLES = {"AXMenuItem", "AXRow", "AXCell", "AXStaticText", "AXGroup", "AXButton", "AXList"}
AUTOFILL = re.compile(
    r"\b(saved passwords?|use (?:saved |strong )?password|passwords? for|manage passwords|autofill|auto-fill|"
    r"from (?:icloud )?keychain|passwords app|suggested password|fill password)\b|[•●]{3,}",
    re.I,
)
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXSecureTextField"}
LINE_ROLES = {"AXTextField", "AXSearchField", "AXComboBox"}

KEY_NAMES = {
    "return": "return", "enter": "return", "kp_enter": "return", "kp_return": "return", "ret": "return",
    "cmd": "cmd", "command": "cmd", "super": "cmd", "meta": "cmd", "win": "cmd",
    "ctrl": "control", "control": "control", "alt": "option", "option": "option", "opt": "option",
    "shift": "shift", "fn": "fn",
    "backspace": "delete", "back_space": "delete", "delete": "forwarddelete", "del": "forwarddelete",
    "forwarddelete": "forwarddelete", "space": "space", "spacebar": "space", " ": "space",
    "esc": "escape", "escape": "escape", "tab": "tab",
}


def ok(reason: str = "") -> dict:
    return {"verdict": "allow", "reason": reason}


def ask(reason: str, **extra) -> dict:
    """extra: closes=True (quits or closes: asks even with confirmations off), control=True (presses one control
    whose name or dialog is risky: what remembered.py may keep a yes to)."""
    return {"verdict": "ask", "reason": reason, **extra}


def block(reason: str) -> dict:
    return {"verdict": "block", "reason": reason}


def keys_of(combo: str) -> set[str]:
    """`ctrl+shift+Tab`, `cmd+Return`, `super+BackSpace` -> {"control", "shift", "tab"} ...
    BackSpace is the Mac delete key (`delete`), Delete is forward delete."""
    parts = [p for p in re.split(r"\+", combo.strip()) if p] or ([combo] if combo else [])
    out = set()
    for p in parts:
        k = p.strip().lower()
        if k.startswith(("left_", "right_")) and k.split("_", 1)[1] in KEY_NAMES:
            k = k.split("_", 1)[1]
        elif k.startswith(("l", "r")) and k[1:] in ("shift", "ctrl", "cmd", "alt", "option", "command"):
            k = k[1:]
        out.add(KEY_NAMES.get(k, k))
    return out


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
    if not el:
        return False
    if el.get("secure") or "secure" in str(el.get("subrole", "")).lower() or "secure" in str(el.get("role", "")).lower():
        return True
    return str(el.get("role", "")) in TEXT_ROLES and bool(PASSWORD_FIELD.search(normalize(_text(el))))


def _chat_context(ctx: dict) -> bool:
    """Return in the focused box sends: a chat app, or a chat page in a browser."""
    app = str(ctx.get("front_app") or "")
    if CHAT_APPS.search(app):
        return True
    title = str(ctx.get("window_title") or "")
    return bool(BROWSERS.search(app) and CHAT_PAGES.search(title))


def _message_box(el: dict | None, ctx: dict) -> bool:
    """The focused element holds a message (Return or Cmd+Return there can send)."""
    if not el:
        return False
    role = str(el.get("role") or "")
    named = bool(MESSAGE_BOX.search(normalize(_text(el))))
    if role == "AXTextArea" and (named or _chat_context(ctx) or MAIL_APPS.search(str(ctx.get("front_app") or ""))):
        return True
    return named and role in TEXT_ROLES


def _click(ctx: dict, target: dict | None) -> dict:
    app = str(ctx.get("front_app") or "")
    role = str((target or {}).get("role") or "")
    names = element_names(target)
    dialog = element_dialog(target)
    if not target or not (names or role or dialog):
        return ok("nothing known under the point")
    if names and all(backs_out(x) for x in names):
        return ok("backs out")
    if role in AUTOFILL_ROLES and AUTOFILL.search(normalize(" ".join(names))):
        return ok("saved-password autofill")
    if role in TEXT_ROLES or role == "AXSecureTextField":
        return ok("focuses a field")  # typing into it is checked on its own
    why = floor(target)
    if why:
        return ask(why, control=True)
    if SETTINGS_APPS.match(app.strip()) and role in SETTING_ROLES:
        return ask(f"changes a system or password setting ({_name(target)})")
    if role in SETTING_ROLES - {"AXMenuItem"} and SECURITY_PAGE.search(str(ctx.get("window_title") or "")):
        return ask(f"changes an account or security setting ({_name(target)})")
    return ok()


def _combo(keys: set[str], platform: str) -> dict | None:
    """The ask for a combo that deletes files, quits or closes, or sends; else None."""
    c = combos_for(platform)
    combo = "+".join(sorted(keys))
    if any(k <= keys for k in c["close"]):
        return ask(f"{CLOSE_REASON} ({combo}), which can lose unsaved work", closes=True)
    if any(k <= keys for k in c["send"]):
        return ask(f"a send shortcut ({combo})")
    if any(k <= keys for k in c["confirm"]):
        return ask(f"deletes the selection ({combo})")
    return None


SPREADSHEET_APPS = re.compile(r"\b(Microsoft Excel|Numbers|LibreOffice|Calc|Keynote|Microsoft PowerPoint|Pages|"
                              r"Microsoft Word|TextEdit)\b", re.I)    # grids, slides and documents: no send


def _spreadsheet(ctx: dict) -> bool:
    """Typing into a spreadsheet, slides or a document (Excel, Keynote, Pages...): Tab and Return only move
    between cells, indent or start a new line or slide there; nothing is sent."""
    focused = ctx.get("focused") or {}
    role = str(focused.get("role") or "")
    app = ctx.get("front_app")
    app = str((app.get("name") if isinstance(app, dict) else app) or "")
    return role in ("AXCell", "AXTable") or bool(SPREADSHEET_APPS.search(app))


# A terminal tab whose title says a program runs in it (Claude Code and Codex mark theirs with a spinner glyph):
# typed text goes to that program, not to a shell. Nova once typed a command into the user's own agent session.
BUSY_TERMINAL_GLYPH = re.compile(r"^\s*[\u2733\u273b\u273d\u2736\u2722\u2726\u25d0-\u25d3\u2800-\u28ff\u00b7]")
BUSY_TERMINAL_WORDS = re.compile(r"\b(claude|codex|hermes|aider|gemini|openclaw|vim|nvim|nano|emacs|ssh|mosh|python3?|"
                                 r"ipython|node|irb|psql|mysql|sqlite3|redis-cli|top|htop|btop|less|man|tmux|screen)\b", re.I)


def busy_terminal(title: str) -> str | None:
    """What runs in a terminal tab, from its title; None for a shell (or an unknown title)."""
    t = str(title or "")
    if BUSY_TERMINAL_GLYPH.search(t):
        return "an agent session"
    m = BUSY_TERMINAL_WORDS.search(t)
    return m.group(1) if m else None


def _type(text: str, ctx: dict) -> dict:
    focused = ctx.get("focused") or {}
    secure = ctx.get("secure_input")
    if secure is None:
        secure = secure_input_on()
    if secure or _is_secure(focused):
        return block("typing into a password field is refused: the user types passwords themselves")
    if DENY_TEXT.search(text) or DENY_TEXT.search(normalize_for_deny(text)):
        return block("shell text that wipes data or runs a script from the network")
    app = str(ctx.get("front_app") or "")
    plat = platform_of(ctx)
    if TERMINALS.search(app):
        prog = busy_terminal(str(ctx.get("window_title") or ""))
        if prog:
            # An ask, not a block: when the user told Nova to type there (an instruction for their agent),
            # the relaxed level lets it through; otherwise the text would land in a program by surprise.
            return ask(f"this terminal tab is running {prog}: typed text goes to it, not to a shell. "
                       "If the user did not mean that program, press cmd+t for a new tab and type there")
    # The Windows check reads the raw text: normalize_for_deny drops
    # backslashes, which are path separators on Windows.
    if plat == "windows" and WINDOWS_DENY_TEXT.search(text):
        return block("Windows shell text that deletes, formats or kills")
    agent = starts_agent(text, terminal=bool(TERMINALS.search(app)) or plat != "macos")
    if agent == "deny":
        return block("starts another agent with its checks off")
    if agent == "confirm":
        return ask("starts another agent (a command that acts on the computer by itself)")
    held = held_keys(ctx)
    if held & CHORD_MODIFIERS:
        # Under a held Cmd, Control or Option each typed character is a
        # chord: hold cmd, hold shift, type "d" is Cmd+Shift+D.
        for ch in text:
            v = _combo(held | {typed_key(ch)}, plat)
            if v is not None:
                return v
    breaks = [i for i, ch in enumerate(text) if ch in LINE_BREAKS]
    if _tab_then_press(text) and not _spreadsheet(ctx):     # cells: Tab and Return move between cells
        return ask("leaves the field with Tab, then presses Space or Return on whatever is next")
    if not breaks:
        return ok()
    role = str(focused.get("role") or "")
    if TERMINALS.search(app):
        return ask("Return runs the typed command in the terminal")
    if _chat_context(ctx) or _message_box(focused, ctx):
        return ask("Return sends the message")
    single = len(breaks) == 1 and breaks[0] == len(text) - 1
    if single and (role in LINE_ROLES or not role):
        if focused and risky(_text(focused)):
            return ask(f"Return submits {_name(focused)}")
        return ok("one line and Return")
    if role == "AXTextArea" and not MAIL_APPS.search(app):
        return ok("line breaks in a document")
    if MAIL_APPS.search(app) and role == "AXTextArea":
        return ok("line breaks in a mail body")
    if _spreadsheet(ctx):
        return ok("rows in a spreadsheet")
    return ask("typed text presses Return several times")


def _key(combo: str, ctx: dict) -> dict:
    # A key goes down with every key already held: hold cmd, then Return,
    # is Cmd+Return (gate.py keys_down).
    keys = keys_of(combo) | held_keys(ctx)
    app = str(ctx.get("front_app") or "")
    focused = ctx.get("focused") or {}
    role = str(focused.get("role") or "")
    mods = keys & MODIFIER_KEYS
    plat = platform_of(ctx)
    c = combos_for(plat)
    if keys and not (keys - MODIFIER_KEYS):
        return ok("a modifier alone does nothing yet")
    if any(k <= keys for k in c["close"]):
        # Quitting an app and closing a window or tab can lose unsaved work
        # and whatever the window held: they always ask, in every app, also
        # with confirmations off.
        return ask(f"{CLOSE_REASON} ({'+'.join(sorted(keys))}), which can lose unsaved work", closes=True)
    if any(k <= keys for k in c["send"]) or keys == {"control", "return"} and _message_box(focused, ctx):
        return ask("a send shortcut")
    if any(k <= keys for k in c["confirm"]) and (app.strip().lower() == "finder" or role not in TEXT_ROLES):
        return ask("deletes the selection (moves it to the Trash or deletes it for good)")
    if keys == {"return"}:  # Shift+Return is a new line in chat apps
        if TERMINALS.search(app):
            return ask("Return runs the command in the terminal")
        if _chat_context(ctx) and role in TEXT_ROLES or _message_box(focused, ctx):
            return ask("Return sends the message")
        if focused and role not in TEXT_ROLES and risky(_text(focused)):
            return ask(f"Return presses {_name(focused)}", control=True)
        if role in LINE_ROLES and risky(_text(focused)):
            return ask(f"Return submits {_name(focused)}")
        return ok()
    if "space" in keys and not mods and focused and role not in TEXT_ROLES and risky(_text(focused)):
        return ask(f"Space presses {_name(focused)}", control=True)
    return ok()


def _open(name: str) -> dict:
    """Open an app, a folder or a link: only safe targets (open_link, open_path_ok)."""
    n = name.strip()
    if not n:
        return ask("nothing named to open")
    if n.startswith(("/", "~")):
        why = opening.open_path_ok(n)
        return block(why) if why else ok()
    url, why = opening.open_link(n) if (opening._SCHEME.match(n) or opening._DOMAIN.match(n.split("/")[0])) else (n, None)
    if why and opening._SCHEME.match(n):
        return block(why)
    return ok()


def _drop(ctx: dict, target: dict | None) -> dict:
    """A drop (the end of a drag, a mouse button let go) on `target`."""
    if not target:
        return ok()
    if names_signature(target):
        return ask(f"draws on {_name(target)}, which signs for the user")
    if any(risky(n) for n in element_names(target)) or risky(_text(target)):
        return ask(f"drops onto {_name(target)}")
    d = element_dialog(target)
    if d and risky(d) and not backs_out(own_name(target)):
        return ask(f"drops onto {_name(target)} in a dialog that says {d[:80]!r}")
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


def _strict(name: str, inp: dict, ctx: dict) -> dict | None:
    if not ctx.get("strict") or name not in POINTER_ACTIONS:
        return None
    pts = [inp[k] for k in ("coordinate", "start_coordinate") if inp.get(k) is not None]
    for x, y in pts:
        if not near_known(float(x), float(y), ctx.get("known")):
            return block("raw coordinates not near an element found this turn: find the target first")
    return None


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
        if name == "shell":
            if read_only_command(str(inp.get("text") or "")):
                return ok("a terminal command that only reads")
            return ask("the terminal command can change things on this Mac")
        return ask(f"unknown action {name!r}")
    except Exception as exc:  # a bug here must not let an action through unchecked
        return ask(f"safety check failed: {type(exc).__name__}")


def timed(name: str, inp: dict | None = None, ctx: dict | None = None) -> tuple[dict, float]:
    """check_action and its time in milliseconds."""
    t = time.perf_counter()
    v = check_action(name, inp, ctx)
    return v, (time.perf_counter() - t) * 1000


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
    texts = element_names(el) + [element_dialog(el), str(el.get("ancestor") or "")]
    return any(t and any(SIGNATURE.search(r) for r in readings(t)) for t in texts)
