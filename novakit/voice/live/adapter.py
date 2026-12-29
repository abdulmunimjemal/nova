"""How the live session reaches Nova: its tools, the mic and speakers, the screen, the check and handing a task over."""
from __future__ import annotations

import sys
from types import SimpleNamespace
from novakit.core import user as user_profile
from novakit.core.types import Origin, Turn
from novakit.core.log import log
from novakit.hands import displays
from novakit.voice.live import base
from novakit.voice.live.agent import CHECK_SYSTEM, parse_probability
from novakit.brain import providers     # the swappable provider layer


# ---------------------------------------------------------------- the Nova side
def nova_module(nova):
    """Nova's helpers the adapter uses: USER_NAME, log, screenshot_jpeg, image_block. A stand-in Nova (the
    tests) brings its own in its module; the real Nova's live in novakit."""
    mod = sys.modules.get(type(nova).__module__)
    if mod is not None and hasattr(mod, "screenshot_jpeg"):
        return mod
    return SimpleNamespace(USER_NAME=user_profile.name(), log=log, screenshot_jpeg=displays.screenshot_jpeg,
                           image_block=displays.image_block)


class NovaAdapter:
    """Connects a LiveSession to a running Nova object (novakit/app/runtime.py). Only attribute access, no edits."""

    def __init__(self, nova, settings: dict | None = None):
        self.nova = nova
        self.brain = nova.brain
        self.live = (settings or {}).get("live") or {}
        self.mod = nova_module(nova)   # the running module: USER_NAME, screenshot_jpeg, image_block, log
        self.user_name = getattr(self.mod, "USER_NAME", "the user")
        self._played_any = False

    # tools
    def tools(self) -> list[dict]:
        return self.brain.tools()

    def run_tool(self, name, inp):
        return self.brain.run_tool(name, inp)

    def user_said(self, text: str) -> None:
        b = self.brain
        b.user_turns += 1
        b.turn = Turn(Origin.LIVE)
        b.archive("user", text)
        self.mod.log(f"you (live): {text}")

    def said(self, text: str) -> None:
        self.brain.archive("nova", text)
        self.mod.log(f"  nova (live): {text}")

    # audio
    def read_mic(self, timeout: float):
        import queue as _q
        try:
            return self.nova.audio.mic.get(timeout=timeout)
        except _q.Empty:
            return None

    def play(self, pcm: bytes, rate: int) -> None:
        import numpy as np
        out = base.pcm16_to_float(base.resample_pcm16(pcm, rate, 48_000))
        if out.size:
            self.nova.overlay.state("speaking")
            self.nova.audio.play(out.astype(np.float32))

    def flush_audio(self) -> None:
        try:
            self.nova.audio.flush()
        except Exception:
            pass

    # screen and display
    def screenshot(self) -> bytes | None:
        return self.mod.screenshot_jpeg(max_side=1280)

    def caption(self, text: str) -> None:
        try:
            self.nova.overlay.caption(text)
        except Exception:
            pass

    def show(self, text: str) -> None:
        self.caption(text)

    def state(self, name: str) -> None:
        try:
            self.nova.overlay.state(name)
        except Exception:
            pass

    def should_stop(self) -> bool:
        return bool(getattr(self.brain, "sleep_requested", False))

    # verifier
    def check(self, question: str, jpeg: bytes) -> float | None:
        client, model = self._check_client()
        msg = client.messages.create(
            model=model, max_tokens=60, system=CHECK_SYSTEM,
            messages=[{"role": "user", "content": [self.mod.image_block(jpeg), {"type": "text", "text": question}]}])
        text = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
        return parse_probability(text)

    def _check_client(self):
        vendor = (self.live.get("check_provider") or "").strip()
        model = (self.live.get("check_model") or "").strip()
        if vendor:
            return providers.get_client(vendor, model=model or None), model or None
        st = self.brain.settings.get()
        return self.nova.keys.client, model or st.get("background_model") or self.nova.args.model

    # hand-off to the main brain
    def busy(self) -> bool:
        return bool(getattr(self.nova, "busy", False))

    def handoff(self, text: str) -> str:
        """Run one full Nova turn on the planner (main brain, all tools, its own voice) and return its last
        words as the note for the live model."""
        n = self.nova
        b = self.brain
        b.turn = Turn(Origin.LIVE)
        n.converse([{"type": "text", "text": f"[handed over from the live voice session] {text}"}])
        for m in reversed(b.history):
            if m.get("role") == "assistant":
                c = m.get("content")
                if isinstance(c, str):
                    return c[:400]
                parts = [getattr(x, "text", None) or (x.get("text") if isinstance(x, dict) else None) for x in c or []]
                return " ".join(p for p in parts if p)[:400]
        return ""

    def stop_job(self) -> None:
        self.nova.interrupt.set()
        try:
            self.brain.drop_approval("stop")          # a yes after a stop approves nothing
        except Exception:
            pass
        try:
            self.nova.audio.flush()
        except Exception:
            pass
