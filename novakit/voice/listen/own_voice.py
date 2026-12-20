"""Nova's own voice in what the microphone heard. On speakers without echo cancellation a transcript can hold the
user's words and Nova's last sentences mixed together ("Stop. The score is two ties and no win. Go to sleep.").
These take Nova's words out, so an order between them still counts and Nova never answers itself."""
from __future__ import annotations

import difflib
import re

_UNSPACED = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"   # Thai, Lao, Burmese, Khmer, kana, han
_WORD = re.compile(rf"[{_UNSPACED}]|(?:(?![{_UNSPACED}])[^\W_])+(?:['\u2019][^\W_]+)*")   # there, one character is a word
MIN_RUN = 4             # this many of Nova's words in a row are Nova, fewer may be the user quoting it


_NUM = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())} | {w: str(10 * (i + 2)) for i, w in enumerate(
        "twenty thirty forty fifty sixty seventy eighty ninety".split())}


def _plain(word: str) -> str:
    """One form for what the voice says and what speech to text writes: "forty" and "40", "rounds" and "round"."""
    w = word.lower().replace("\u2019", "'")
    w = _NUM.get(w, w)
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _words(text: str) -> list[tuple[str, int, int]]:
    return [(_plain(m.group(0)), m.start(), m.end()) for m in _WORD.finditer(text or "")]


def word_count(text: str) -> float:
    """Words in a text; in a script without spaces, two characters count as one."""
    return sum(0.5 if re.match(f"[{_UNSPACED}]", w) else 1 for w, _, _ in _words(text))


def _runs(heard: list[str], said: list[str], least: int) -> list[tuple[int, int]]:
    """Where runs of `said` sit in `heard`, as (start, end) word positions. One misheard word inside a run is
    part of it."""
    m = difflib.SequenceMatcher(None, heard, said, autojunk=False)
    blocks = [b for b in m.get_matching_blocks() if b.size]
    out, i = [], 0
    while i < len(blocks):
        start, end, hits, b_end = blocks[i].a, blocks[i].a + blocks[i].size, blocks[i].size, blocks[i].b + blocks[i].size
        while i + 1 < len(blocks) and blocks[i + 1].a - end <= 1 and blocks[i + 1].b - b_end <= 2:
            i += 1
            end, hits, b_end = blocks[i].a + blocks[i].size, hits + blocks[i].size, blocks[i].b + blocks[i].size
        if hits >= least:
            out.append((start, end))
        i += 1
    return out


def own_share(text: str, said) -> float:
    """How much of `text` is Nova's recent sentences, 0 to 1."""
    heard = [w for w, _, _ in _words(text)]
    if not heard:
        return 0.0
    mine: set[int] = set()
    for s in said or ():
        own = [w for w, _, _ in _words(s)]
        for a, b in _runs(heard, own, min(MIN_RUN, max(2, len(own)), max(2, len(heard)))):
            mine.update(range(a, b))
    return len(mine) / len(heard)


def without_own(text: str, said) -> str:
    """`text` with the runs of Nova's recent sentences taken out; the user's words and their punctuation stay."""
    words = _words(text)
    heard = [w for w, _, _ in words]
    cut: set[int] = set()
    for s in said or ():
        for a, b in _runs(heard, [w for w, _, _ in _words(s)], MIN_RUN):
            cut.update(range(a, b))
    if not cut:
        return text
    out, k = [], 0
    while k < len(words):
        if k in cut:
            while k < len(words) and k in cut:
                k += 1
            out.append(". ")
            continue
        end = words[k + 1][1] if k + 1 < len(words) else len(text)
        out.append(text[words[k][1]:end])
        k += 1
    return re.sub(r"\s*\.(?:\s*[.,;])+\s*", ". ", "".join(out)).strip(" .,;") or ""
