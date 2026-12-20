"""The listener transcribes during the end-of-speech pause and drops that text if speech resumes."""
import queue
import threading

import numpy as np

from novakit.voice.listen import listener as nova_listener  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402


class FakeAudio:
    def __init__(self, levels):
        self.mic = queue.Queue()
        for lv in levels:
            self.mic.put(np.full(nova_listener.FRAME, lv, dtype=np.float32))
        self.speaking = False

    def drain_mic(self):
        pass


def run_listener(levels):
    calib = [0.001] * 30
    audio = FakeAudio(calib + levels)
    ev = queue.Queue()
    calls = []
    lis = nova_listener.Listener(audio, ev, nova_overlay_state.NullOverlay(), 0.4)
    lis.early = lambda a: (calls.append(len(a)), f"text{len(a)}")[1]
    threading.Thread(target=lis.run, daemon=True).start()
    return ev.get(timeout=5), calls, lis


def test_early_transcript_ready_at_end():
    sil = int(0.4 * nova_listener.MIC_RATE / nova_listener.FRAME)
    (kind, audio, barge, spec), calls, _ = run_listener([0.1] * 20 + [0.0005] * (sil + 2))
    assert spec is not None and spec["done"].wait(1)
    assert spec["text"].startswith("text")


def test_resumed_speech_drops_early_transcript():
    sil = int(0.4 * nova_listener.MIC_RATE / nova_listener.FRAME)
    (kind, audio, barge, spec), calls, _ = run_listener(
        [0.1] * 20 + [0.0005] * (sil // 2 + 1) + [0.1] * 10 + [0.0005] * (sil + 2))
    assert spec is not None and spec["done"].wait(1)
    assert len(calls) == 2                      # one dropped at the resume, one for the real end
    n = int(spec["text"][4:])
    assert n > 20 * nova_listener.FRAME + 10 * nova_listener.FRAME   # the final early transcript covers the resumed words


def test_while_a_voice_is_learned_what_is_said_goes_nowhere_else():
    sil = int(0.4 * nova_listener.MIC_RATE / nova_listener.FRAME)
    ev, learned, other = queue.Queue(), queue.Queue(), []
    audio = FakeAudio([0.001] * 30 + [0.1] * 120 + [0.0005] * (sil + 2))
    lis = nova_listener.Listener(audio, ev, nova_overlay_state.NullOverlay(), 0.4)
    lis.early = lis.partial = lambda a: other.append("transcribed") or "stop"
    lis.on_partial, lis.on_speech_start = lambda *a: other.append("partial"), lambda: other.append("start")
    lis.learn = learned.put
    threading.Thread(target=lis.run, daemon=True).start()
    assert len(learned.get(timeout=5)) > 100 * nova_listener.FRAME
    assert ev.empty() and other == []
