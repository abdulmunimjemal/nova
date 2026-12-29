"""A new Mac: what setup's pages ask of the running Nova, the first talk, and learning the user's voice."""
from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np
from novakit.assistant import first_talk
from novakit.core.types import Origin, Turn
from novakit.brain.decide import heard_gate
from novakit.brain.providers import runtime_errors
from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.integrations import agents_bridge, connectors
from novakit.integrations import service_accounts
from novakit.setup import doctor
from novakit.setup import flow as setup_flow
from novakit.voice.listen import voiceid

KEEP_VOICE_S = 20 * 60                # how long something said may still be used to learn the voice
KEEP_VOICE = 8
LESSON_TRIES = 2                      # learning and testing, before setup skips it
LESSON_IDLE_S = 10                    # setup's voice page was closed: the lesson is over


class FirstRunMixin:
    # ------------------------------------------------------------------------------------ setup's last page
    def use_chosen_model(self) -> None:
        """The model picked in setup or Settings counts from now on, not from the next start."""
        if not getattr(self.args, "model_given", False):
            self.args.model = setup_flow.brain_model(self.args.model, False)

    def setup_check(self, ask: bool) -> dict:
        """Does it hear, speak, decide and think? ask: try the model now (one request), even when it answered before."""
        if self.decider.status != "ready":
            self.decider.warm()
        return {"ok": True, "hearing": bool(self.ears.ready), "speaking": bool(self.tts.ready),
                "deciding": self.decider.status == "ready" or not self.decider.enabled(), "thinking": self._thinking(ask)}

    def _thinking(self, ask: bool) -> dict:
        self.use_chosen_model()
        p = self.brain.settings.get().get("provider") or {}
        which = (p.get("name"), p.get("model"), p.get("base_url"))
        got = getattr(self, "_thought", None)
        if got is None or got["which"] != which or ask and got["state"] != "checking":
            got = self._thought = {"which": which, "state": "checking", "message": ""}
            threading.Thread(target=self._try_model, args=(got,), daemon=True, name="setup-model").start()
        return {k: got[k] for k in ("state", "message")}

    def _try_model(self, got: dict) -> None:
        vendor = str(getattr(self.keys, "vendor", "") or "anthropic")
        try:
            self.brain.ask_once()
            got["state"] = "ok"
        except Exception as e:
            log(f"  (setup: the model did not answer: {type(e).__name__})")
            d = runtime_errors.diagnose(vendor, e)
            got.update(state="error", message=runtime_errors.sentence(d) + "." if d else
                       "The model did not answer. Go back and check the key and the model.")

    # ------------------------------------------------------------------------------------------ the first talk
    def first_facts(self) -> list[str]:
        """What Nova found on this Mac, in words for the model."""
        out = [f"Their name: {user_profile.saved_name(self.brain.settings.get()) or 'not given yet'}."]

        def add(what, fn):
            try:
                out.append(fn())
            except Exception as e:
                log(f"  (first talk: {what} unknown: {type(e).__name__})")
        add("permissions", self._missing_permissions)
        add("services", self._found_services)
        add("accounts", lambda: "Google accounts signed in with you directly: " + (
            ", ".join(connectors.google.accounts()) if connectors.google.configured() else
            "none; only needed for what no account above reaches") + ".")
        add("agents", lambda: " ".join(f"{a['label']} is on this Mac; you use what it knows." for a in agents_bridge.detect()
                                       if a.get("mode") != "separate"))
        add("voice", lambda: self.voice_status())
        add("choices", self._still_off)
        return [x for x in out if x]

    @staticmethod
    def _missing_permissions() -> str:
        off = [r["name"] for r in doctor.permissions() if not r["ok"]]
        return f"macOS permissions that are still off: {', '.join(off)}. Without one you cannot do its part." if off else ""

    def _still_off(self) -> str:
        """What is off until they choose it, because of what it sends or costs."""
        s = self.brain.settings.get()
        off = []
        if not s["checks"].get("services") and service_accounts.known():
            off.append("looking for news in those services by yourself every hour (checks.services; what only Claude Code reaches uses their plan there)")
        if (s.get("speech") or {}).get("decide") != "model":
            off.append("answering without your name while asleep (speech.decide model; then what is said near the Mac goes to the model "
                       "provider as text)")
        return f"Off until they want it, worth one mention when it fits: {'; '.join(off)}." if off else ""

    def _found_services(self) -> str:
        rows = service_accounts.known()
        asks = [f"{s['label']} ({service_accounts.via(s['account'])})" for s in service_accounts.rows() if s.get("state") == "sign-in"]
        looking = any(t.name == "nova-services-scan" for t in threading.enumerate())
        if not rows:
            return ("What they connected in other programs is still being looked up." if looking else
                    "Nothing they connected in another program (Claude Code, Codex or any other) was found.")
        return ("You found what they connected in other programs, and it works for you as it is, with no new sign-in: "
                + service_accounts.summary(rows) + (f" These want a sign-in in their own program first: {', '.join(asks)}." if asks else "")
                + (" Others are still being looked up." if looking else ""))

    def start_first_talk(self) -> None:
        """Nova speaks first. Runs on the main loop."""
        self.brain.begin_session()
        self.brain.turn = Turn(Origin.SELF)
        self.no_name = False
        self.listener.show_level = True
        log("  (first talk)")
        self.converse([*self.context_block(False), {"type": "text", "text": first_talk.brief(self.first_facts(), began=True)}])
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()
        self.overlay.state("listening")

    # ---------------------------------------------------------------------------------------------- voice ID
    def whose_voice(self, audio, during_speech: bool = False) -> tuple[bool, str | None]:
        """(drop these words, "owner" | "other" | "unknown"); None when no voice was learned."""
        vid = self.voiceid
        if vid is None or not vid.enrolled or audio is None:
            return False, None
        mode = heard_gate.config(self._settings())["voice_id"]
        return heard_gate.voice_check(vid, audio, during_speech, mode, log, user_profile.name())

    def voice_status(self) -> str:
        if self.voiceid is None:
            return "Learning a voice does not work on this Mac."
        if self.voiceid.enrolled:
            return "You know their voice: what others say reaches you marked as another voice."
        return "You have not learned their voice."

    def keep_voice(self, audio, learn: bool = True) -> None:
        """What was just said to Nova, kept in memory only until it is used to learn the voice or too old."""
        if self.voiceid is None or self.voiceid.enrolled or audio is None:
            return
        if voiceid.sample_problem(voiceid.analyze(audio)):
            return
        kept = self.__dict__.setdefault("_voice_kept", deque(maxlen=KEEP_VOICE))
        kept.append((time.time(), np.asarray(audio, dtype=np.float32).copy()))
        if learn and getattr(self, "_voice_wanted", False):
            threading.Thread(target=self._learn_when_enough, daemon=True, name="learn-voice").start()

    def _learn_now(self) -> dict:
        kept = [a for at, a in list(self.__dict__.get("_voice_kept") or ()) if time.time() - at < KEEP_VOICE_S]
        if len(kept) < voiceid.ENROLL_MIN_SAMPLES:
            return {"ok": False, "missing": voiceid.ENROLL_MIN_SAMPLES - len(kept)}
        r = self.voiceid.enroll(kept)
        log(f"  (voice ID: {r.get('message')})")
        if r.get("ok"):
            self._voice_wanted = False
            self._voice_kept.clear()
            self.voiceid.warm_up()
        return r

    def _learn_when_enough(self) -> None:
        """They said yes before there was enough to learn from: done by itself as the talk goes on."""
        try:
            if self._learn_now().get("ok"):
                self.overlay.caption("I know your voice now")
        except Exception as e:
            log(f"  (voice ID failed: {type(e).__name__})")

    # ------------------------------------------------------------------------------------------ setup's voice page
    def voice_lesson(self, do: str) -> dict:
        """do: start (what is said from now on is only for this) | status | stop | forget. Three sentences to learn from, then one
        to test it. A failed test starts the learning once more; a second one gives up and keeps nothing. Ends by itself when
        nobody asks for its status any more."""
        vid, les = self.voiceid, self.__dict__.get("_lesson")
        if vid is None:
            return {"ok": True, "state": "none", "note": self.voice_status()}
        if do == "forget":
            self.voice_tool("forget")
        if do in ("start", "stop", "forget"):
            self._lesson_over = None
            if les:
                self._end_lesson(les)
                les = None
        if do == "start":
            if getattr(self, "call_app", ""):
                return {"ok": True, "state": "off", "note": "You are in a call. Do this when it is over."}
            les = self._lesson = {"note": "", "fails": [], "asked": time.time(), "lock": threading.Lock()}
            if not vid.enrolled:
                self.__dict__.setdefault("_voice_kept", deque(maxlen=KEEP_VOICE)).clear()     # only what is said for this
            self.listener.learn = lambda audio: threading.Thread(
                target=self._lesson_heard, args=(les, audio), daemon=True, name="voice-lesson").start()
            threading.Thread(target=self._watch_lesson, args=(les,), daemon=True, name="voice-lesson-end").start()
        over = self.__dict__.get("_lesson_over") or {}
        state = (("testing" if vid.enrolled else "learning") if les else
                 "learned" if vid.enrolled else "failed" if over.get("fails") else "off")
        out = {"ok": True, "state": state, "have": len(self.__dict__.get("_voice_kept") or ()), "need": voiceid.ENROLL_MIN_SAMPLES,
               "note": "", "fails": list((les or over).get("fails", [])), "passed": state == "learned" and bool(over),
               "listening": bool(les), "hears": False}
        if les:
            les["asked"] = time.time()
            app = self.mic_turn.app
            out.update(note=f"{app} is using the microphone. I go on when it is done." if app else les["note"],
                       hears=bool(self.listener.in_speech))
        return out

    def _lesson_heard(self, les: dict, audio) -> None:
        st = voiceid.analyze(audio)
        why = voiceid.sample_problem(st)
        if why:
            les["note"] = f"That {why}"
            return
        with les["lock"]:
            if self.__dict__.get("_lesson") is not les:
                return
            les["note"] = ""
            try:
                if self.voiceid.enrolled:                       # learned: is it them?
                    r = self.voiceid.verify(audio)
                    log(f"  (voice ID test: {'passed' if r['is_owner'] else 'failed'}, {r['score']:.2f})")
                    if r["is_owner"]:
                        self._end_lesson(les, over=True)
                    else:
                        self._lesson_failed(les, {"score": round(float(r["score"]), 2), "needed": self.voiceid.threshold,
                                                  "snr_db": round(float(st["snr_db"]))})
                    return
                self.keep_voice(audio, learn=False)
                r = self._learn_now()
                if not r.get("ok") and "missing" not in r:
                    if len(self._voice_kept) < 2 * voiceid.ENROLL_MIN_SAMPLES:
                        les["note"] = r.get("message") or ""
                    else:                                       # more sentences do not help
                        self._lesson_failed(les, {"alike": r["quality"]["score"], "snr_db": round(float(st["snr_db"]))})
            except Exception as e:
                log(f"  (voice ID failed: {type(e).__name__})")
                les["note"] = "I could not load what I need for this. Check the internet connection, then say it once more."

    def _lesson_failed(self, les: dict, how: dict) -> None:
        """Once: learn again from the start. Twice: give up. Either way what was learned goes, since it does not know them."""
        les["fails"].append(how)
        if len(les["fails"]) >= LESSON_TRIES:
            self._end_lesson(les, over=True)
        self.voice_tool("forget")
        self._voice_kept.clear()

    def _end_lesson(self, les: dict, over: bool = False) -> None:
        if self.__dict__.get("_lesson") is les:
            self._lesson_over = les if over else None            # how it went, for the page
            self._lesson = self.listener.learn = None

    def _watch_lesson(self, les: dict) -> None:
        while self.__dict__.get("_lesson") is les and time.time() - les["asked"] < LESSON_IDLE_S:
            time.sleep(0.5)
        self._end_lesson(les)

    def voice_tool(self, do: str) -> str:
        """The model's voice_id tool."""
        vid = self.voiceid
        if vid is None or do == "status":
            return self.voice_status()
        if do == "forget":
            vid.reset()
            self._voice_wanted = False
            return "Forgotten. Every voice counts the same again."
        r = self._learn_now()
        if r.get("ok"):
            return ("Learned, from what they said to you. Other voices are not shut out: their words reach you marked, and "
                    "you decide. The setting speech.voice_id gate shuts them out.")
        self._voice_wanted = True
        why = "" if "missing" in r else f" ({r.get('message')})"
        return f"Not enough clear speech yet{why}. It finishes by itself while they go on talking to you; no need to read anything."
