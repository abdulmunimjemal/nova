"""Is this the moment for help nobody asked for? Judged after each finished turn of the others, never on a timer.

The small model on this Mac answers first. A clear "nothing" ends it there; anything else is put to the fast model, which
reads the call so far and names the kind of help. Words to say are drafted at the same time and shown only when the judge
says yes: waiting for one after the other would cost a second more. (One request that judges and writes was tried on 19 Dec
2026 and talked itself into cards nobody needed.) Code only counts: how sure, how often, how the user took the last cards.
The limits come from bench/meeting_bench.py, its tuning half."""
from __future__ import annotations

import threading

from novakit.assistant.meeting.context import who
from novakit.safety import redact
from novakit.voice.listen.own_voice import own_share

NOTHING_P = 0.97            # the small model is this sure that nobody wants anything: nothing is asked further
LOCAL_S = 1.0               # the longest the small model is waited for
SETTLE_S = 4.0              # the longest an unfinished sentence is waited for
EVERY_S = 20.0              # between two cards nobody asked for; what the user is asked is never held back
QUICK_S, QUICK_N = 5.0, 4   # this many cards in a row put away this fast: only what the user is asked from then on
SAME, SAME_S = 0.7, 60.0    # so many of its words in a card from this last minute: the same question
SAID = 0.6                  # so much of what is explained stands in the newest lines
USER = "the user"           # when their name is not known
WINDOW = 8                  # lines the small model reads

ASKED = ("What did the last speaker do with the last words?", [
    "Asked {user} a question, or asked {user} to do something", "Asked another person something",
    "Asked the whole group something", "Told something, answered or chatted: nobody has to react",
    "Stopped in the middle of a sentence"])
HELP = ("What would help {user}, who reads silent notes in this call?", [
    "Words to say now", "Checking a number or a claim that looks wrong", "Explaining a rare technical term", "Nothing"])

JUDGE = """WANTED NOW: decide whether {user} (that is "me", the person you help) needs something on their screen at this moment.
Judge only the newest words, quoted above. The rest of the call is there to understand them. What was asked earlier is over.

talk: in at most 15 words, who says the newest words to whom, with names where the call gives them. The others often talk with
  each other while {user} only listens. A name that is spoken to in the newest words decides. A question without a name goes on
  to the one the speaker was talking with: to {user} only when {user} was called by name or spoke just before.
to: the one they are said to, the same as in talk: a name ({user}'s always in these letters), or "person 2" and so on when there is
  no name, "everyone" or "nobody".
asked: what the newest words want.
  user: they ask {user} something, or ask {user} to do something, and {user} has to answer now
  other: they ask somebody else
  all: they ask the whole group
  none: nobody has to answer. Telling, answering, agreeing, thanking, small talk, saying what is planned or needed
  unfinished: they stop in the middle, and what they want is still to come
about: with asked user or all, the question or request in one short sentence in the language of the call. Else empty.
check: when the newest words have a calculation or a claim that can be checked with the numbers in the call or with what everybody
  knows, check it in at most 15 words. Else empty.
is_false: true only when that check shows that the newest words are surely false.
wrong: with is_false, the false words, copied exactly. Else empty.
term: one abbreviation or technical name, copied exactly from the newest words, that {user} surely has to look up to follow the
  call. Empty when the speaker explains it, when it is what the call is about, when it is a common word in any language, and when
  in doubt. Almost always empty."""
_TEXT = {"type": "string"}
SCHEMA = {"type": "object", "properties": {
    "talk": _TEXT, "to": _TEXT, "asked": {"type": "string", "enum": ["user", "other", "all", "none", "unfinished"]},
    "about": _TEXT, "check": _TEXT, "is_false": {"type": "boolean"}, "wrong": _TEXT, "term": _TEXT},
    "required": ["talk", "to", "asked", "about", "check", "is_false", "wrong", "term"], "additionalProperties": False}


class Draft:
    """Words to say that nobody sees until the judge says yes."""

    def __init__(self, m, words: str):
        self.m, self.words = m, words
        self.text, self.state = "", "writing"           # writing, done or failed
        self.card: tuple | None = None
        self._lock = threading.Lock()

    def write(self) -> None:
        def read(text):
            with self._lock:
                self.text = text
                if self.card:
                    self.m.answers.show(*self.card, text)
        try:
            extra, request = self.m.answers.request({"kind": "say", "question": self.words})
            # a draft nobody wants is read to its end all the same: it is short, and only then is its price known
            r = self.m.model.ask(self.m.context.system(), self.m.context.content(request, "", extra), max_tokens=500, on_text=read)
            self._end("done", r.text)
        except Exception as e:
            self.m.p.log(f"  (meeting draft: {type(e).__name__})")
            self._end("failed", "")

    def _end(self, state: str, text: str) -> None:
        with self._lock:
            self.state, self.text, card = state, text or self.text, self.card
        if card:
            self._close(card)

    def release(self, about: str, ids: list[int]) -> None:
        """The judge said yes: the card opens with what is there already."""
        with self._lock:
            card = self.card = self.m.answers.open("say", about, ids)
            self.m.answers.show(*card, self.text)
            over = self.state != "writing"
        if over:
            self._close(card)

    def _close(self, card: tuple) -> None:
        if self.state == "done":
            self.m.answers.finish(*card, self.text)
        else:
            self.m.answers.fail(*card, "The model could not be reached.", "model")


class Moments:
    def __init__(self, m):
        self.m = m
        self._new: list[dict] = []                 # lines of the others nobody has judged yet
        self._settle: float | None = None          # an unfinished sentence is waited for until then
        self._judging, self._seen = False, 0
        self._last = -1e9                          # when the last card nobody asked for came
        self._shown: set[str] = set()              # terms and numbers that had their card
        self._lock = threading.Lock()

    def heard(self, line: dict) -> None:
        with self._lock:
            if line["channel"] == "them":
                self._new.append(line)
            elif line["channel"] == "me":          # the user talks: whatever was asked, they are on it
                self._new, self._settle = [], None

    def tick(self) -> None:
        mode = self.m.cfg["auto_help"]
        with self._lock:
            if not self._new or self._judging:
                return
            if mode == "off" or not self.m.may_help:
                self._new = []
                return
            if self.m.hearing.talking and self.m.now() - self._new[-1]["t1"] < SETTLE_S:
                return                             # somebody goes on talking
            waited = self._settle is not None and self.m.p.clock() >= self._settle
            if self._settle is not None and not waited and len(self._new) == self._seen:
                return                             # still waiting for the rest
            self._judging, self._seen, lines = True, len(self._new), list(self._new)
        self.m.spawn(self._judge, lines, waited)

    def _judge(self, lines: list[dict], waited: bool) -> None:
        keep = False
        try:
            if self._nothing(lines):
                return
            words = " ".join(ln["text"] for ln in lines[-4:])
            draft = Draft(self.m, words)
            self.m.spawn(draft.write)
            extra = redact.fence("THE NEWEST WORDS OF THE OTHERS", "\n".join(f"{who(ln)}: {ln['text']}" for ln in lines[-4:]), 4000)
            judge = JUDGE.replace("{user}", self.m.user or USER)
            r = self.m.model.ask(self.m.context.system(), self.m.context.content(judge, "", extra), schema=SCHEMA, max_tokens=300)
            self.m.worked(r)
            if r.data["asked"] == "unfinished" and not waited:
                keep = True
            else:
                self._act(r.data, lines, draft)
        except Exception as e:
            keep = True                            # not judged: the next look has these lines again
            self.m.failed(e)
        finally:
            with self._lock:
                self._judging = False
                if keep:
                    self._settle = self._settle or self.m.p.clock() + SETTLE_S
                else:
                    self._new, self._settle = [ln for ln in self._new if ln not in lines], None

    def _nothing(self, lines: list[dict]) -> bool:
        """The small model is sure that the words want nothing."""
        user = self.m.user or "the listener"
        near = self.m.lines[-WINDOW:]
        state = "\n".join([f"A call. {user} listens." + (f" Topic: {self.m.title}." if self.m.title else "")] +
                          [f"{user if ln['channel'] == 'me' else who(ln)}: {ln['text']}" for ln in near])
        asked = self.m.p.choose(state, {n: (q.replace("{user}", user), [o.replace("{user}", user) for o in options])
                                        for n, (q, options) in (("asked", ASKED), ("help", HELP))})
        got = asked.wait(LOCAL_S) if asked else None
        if not got:
            return False
        return list(got["asked"].values())[3] >= NOTHING_P and list(got["help"].values())[3] >= NOTHING_P

    def _act(self, got: dict, lines: list[dict], draft: Draft) -> None:
        many, now, to = self.m.cfg["auto_help"] == "many", self.m.p.clock(), got["to"].strip().casefold()
        ids = [ln["id"] for ln in lines[-2:]]
        if (got["asked"] == "user" and to == (self.m.user or USER).casefold()) or (many and got["asked"] == "all"):
            about = got["about"].strip() or lines[-1]["text"]
            if not self._answered(about):
                self._last = now
                draft.release(about, ids)
            return
        # what was said a while ago is not worth a card any more: the words have to stand in the newest lines
        wrong, term = (x if x and own_share(x, [ln["text"] for ln in lines]) >= SAID else ""
                       for x in (got["wrong"].strip() if got["is_false"] else "", got["term"].strip()))
        what = wrong or term
        if not what or what.casefold() in self._shown or self.annoyed or now - self._last < EVERY_S:
            return
        self._shown.add(what.casefold())
        self._last = now
        self.m.answers.start("explain", "auto", what, ids, known=got["check"] if wrong else "")

    def _answered(self, about: str) -> bool:
        """The same question already has its card, made a moment ago."""
        return any(c["kind"] == "say" and self.m.now() - c["t"] < SAME_S and own_share(about, [c["question"]]) >= SAME
                   for c in self.m.answers.cards.values())

    @property
    def annoyed(self) -> bool:
        """The last cards nobody asked for were all put away at once."""
        cards = [c for c in self.m.answers.cards.values() if c["origin"] == "auto"][-QUICK_N:]
        return len(cards) == QUICK_N and all(c["dismissed_at"] is not None and c["dismissed_at"] - c["t"] <= QUICK_S
                                             for c in cards)
