"""The sound of a call: cut into spoken pieces with their times, and a helper that is started again when it stops. The helper
here is a small script; no sound is recorded."""
import time

import numpy as np

from novakit.voice.listen import call_audio


def test_segmenter_cuts_speech_pieces():
    pieces = []
    seg = call_audio.Segmenter(lambda audio, t0, t1: pieces.append((audio, t0, t1)))
    t = np.arange(16000) / 16000
    tone = (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    quiet = np.zeros(16000, dtype=np.float32)
    for chunk in (quiet, tone, quiet, tone[:4000], quiet):
        seg.feed(chunk)
    audio, t0, t1 = pieces[0]
    assert len(pieces) == 1 and 0.9 < len(audio) / 16000 < 1.8        # the short burst is under MIN_VOICED_S
    assert abs(t0 - 1.0) < 0.05 and abs(t1 - 2.0) < 0.05              # when it was said, not when it was cut


def test_a_long_remark_is_cut_where_it_is_quietest():
    pieces = []
    seg = call_audio.Segmenter(lambda audio, t0, t1: pieces.append((t0, t1)))
    t = np.arange(16000 * 15) / 16000
    talk = (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    talk[int(10.5 * 16000):int(10.7 * 16000)] = 0                     # a breath, too short to end a piece
    seg.feed(talk)
    assert len(pieces) == 1 and abs(pieces[0][1] - 10.5) < 0.05
    seg.feed(np.zeros(16000, dtype=np.float32))
    assert 10.4 < pieces[1][0] < 10.8 and abs(pieces[1][1] - 15) < 0.05


def helper_script(tmp_path, body):
    f = tmp_path / "helper"
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return f


def test_a_capture_that_stops_is_started_again_and_then_given_up(tmp_path, monkeypatch):
    monkeypatch.setattr(call_audio.CallAudio, "RETRY_S", (0.01, 0.01, 0.01))
    gaps, probs, log = [], [], tmp_path / "runs"
    cap = call_audio.CallAudio("zoom.us", on_piece=lambda *a: None, on_problem=probs.append, log=lambda *_: None,
                               on_gap=lambda a, b: gaps.append(b - a),
                               helper=helper_script(tmp_path, f"echo x >> {log}\nexit 1\n"))
    cap.start()
    until(lambda: probs)
    assert len(log.read_text().split()) == 4 and len(gaps) == 3 and "stopped" in probs[0]


def test_no_permission_is_said_at_once(tmp_path):
    probs = []
    call_audio.CallAudio("zoom.us", on_piece=lambda *a: None, on_problem=probs.append, log=lambda *_: None,
                         helper=helper_script(tmp_path, "exit 3\n")).start()
    until(lambda: probs)
    assert "Screen Recording" in probs[0]


def test_a_silent_helper_is_started_again_without_giving_up(tmp_path, monkeypatch):
    monkeypatch.setattr(call_audio.CallAudio, "STALL_S", 0.05)
    probs, log = [], tmp_path / "runs"
    cap = call_audio.CallAudio("zoom.us", on_piece=lambda *a: None, on_problem=probs.append, log=lambda *_: None,
                               helper=helper_script(tmp_path, f"echo x >> {log}\nexec sleep 30\n"))
    cap.start()
    until(lambda: log.exists() and len(log.read_text().split()) >= 3)
    cap.stop()
    assert not probs


def until(ready, seconds=5):
    end = time.time() + seconds
    while not ready() and time.time() < end:
        time.sleep(0.01)
    assert ready()
