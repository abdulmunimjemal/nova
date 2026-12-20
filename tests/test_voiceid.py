"""Tests for novakit/voice/listen/voiceid.py. Offline.

Most tests use a tiny fake embedder (pitch-based) so they run in milliseconds.
The last tests use the real CAM++ model with macOS `say` voices; they are skipped
when the model file, sherpa-onnx or `say` is not available.
"""

import json
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novakit.voice.listen import voiceid as V  # noqa: E402

SR = 16000


# ----------------------------------------------------------------------------
# synthetic "speech" and a fake embedder


def fake_speech(f0=120.0, seconds=4.0, noise=0.002, seed=0, level=0.3):
    """Harmonic voice with a syllable-like on/off envelope and a quiet noise floor."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    jitter = 1.0 + 0.01 * np.sin(2 * np.pi * 0.7 * t + seed)
    phase = 2 * np.pi * np.cumsum(f0 * jitter) / SR
    voice = sum(np.sin(k * phase) / k for k in range(1, 6))
    env = (np.sin(2 * np.pi * 3.0 * t + seed) > -0.3).astype(float)
    env = np.convolve(env, np.ones(160) / 160, "same")
    x = level * voice / np.max(np.abs(voice)) * env + noise * rng.standard_normal(len(t))
    return x.astype(np.float32)


def fake_embedder(x):
    """64-dim 'voiceprint': a bump at the strongest pitch between 80 and 400 Hz."""
    if len(x) < SR // 4:
        return None
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    band = (freqs >= 80) & (freqs <= 400)
    f0 = freqs[band][np.argmax(spec[band])]
    centers = np.linspace(80, 400, 64)
    return np.exp(-(((centers - f0) / 15.0) ** 2)).astype(np.float32)


def owner_samples(n=5, f0=120.0):
    return [fake_speech(f0 + i, 4.0, seed=i) for i in range(n)]


@pytest.fixture
def vid(tmp_path):
    return V.VoiceID(dir=tmp_path, embedder=fake_embedder)


# ----------------------------------------------------------------------------
# logic tests (fake embedder)


def test_sentences():
    assert len(V.ENROLL_SENTENCES) == 6
    assert any("Hey Nova" in s for s in V.ENROLL_SENTENCES)


def test_not_enrolled_means_voice_id_off(vid):
    assert not vid.enrolled
    r = vid.verify(fake_speech(250))
    assert r["is_owner"] is True and r["confident"] is False and r["enrolled"] is False


def test_enroll_and_verify(vid, tmp_path):
    r = vid.enroll(owner_samples())
    assert r["ok"], r["message"]
    assert r["quality"]["accepted"] == 5
    assert vid.enrolled
    for name in ("anchor.npy", "adapted.npy", "enrollment.npy", "voiceid.json"):
        assert (tmp_path / name).exists()
    # no raw audio is kept
    assert not [p for p in tmp_path.iterdir() if p.suffix in (".wav", ".aiff", ".raw")]
    assert np.load(tmp_path / "enrollment.npy").shape == (5, 64)

    me = vid.verify(fake_speech(121, 3.0, seed=9))
    assert me["is_owner"] and me["confident"] and me["score"] > 0.9
    other = vid.verify(fake_speech(240, 3.0, seed=9))
    assert not other["is_owner"] and other["confident"] and other["score"] < 0.2


def test_short_audio_is_not_confident(vid):
    vid.enroll(owner_samples())
    r = vid.verify(fake_speech(120, 0.6, seed=3))
    assert r["confident"] is False
    r = vid.verify(np.zeros(800, dtype=np.float32))
    assert r["confident"] is False and r["is_owner"] is False


def test_enroll_rejects_bad_samples(vid):
    short = fake_speech(120, 1.0)
    quiet = fake_speech(120, 4.0, level=0.001, noise=0.0)
    noisy = fake_speech(120, 4.0, noise=0.3)
    r = vid.enroll([short, quiet, noisy, fake_speech(120, 4.0)])
    assert not r["ok"]
    assert not vid.enrolled
    msg = r["message"].lower()
    assert "too short" in msg and "too quiet" in msg and "noise" in msg
    assert "\u2014" not in r["message"]
    probs = [s["problem"] for s in r["quality"]["samples"]]
    assert probs[3] is None


def test_enroll_drops_a_different_voice(vid):
    samples = owner_samples(5)
    samples[2] = fake_speech(300, 4.0, seed=2)  # someone else
    r = vid.enroll(samples)
    assert r["ok"], r["message"]
    assert r["quality"]["accepted"] == 4
    assert "Recording 3" in r["message"]


def test_failed_enroll_keeps_old_voiceprint(vid):
    assert vid.enroll(owner_samples())["ok"]
    before = np.load(vid.dir / "anchor.npy")
    assert not vid.enroll([fake_speech(200, 0.5)])["ok"]
    assert vid.enrolled
    assert np.allclose(before, np.load(vid.dir / "anchor.npy"))


def test_threshold_persists_and_validates(vid, tmp_path):
    assert vid.threshold == V.DEFAULT_THRESHOLD
    vid.set_threshold(0.62)
    assert V.VoiceID(dir=tmp_path, embedder=fake_embedder).threshold == 0.62
    with pytest.raises(ValueError):
        vid.set_threshold(1.5)


def test_persistence_and_model_mismatch(vid, tmp_path):
    vid.enroll(owner_samples())
    again = V.VoiceID(dir=tmp_path, embedder=fake_embedder)
    assert again.enrolled
    assert again.verify(fake_speech(121, 3.0, seed=4))["is_owner"]
    meta = json.loads((tmp_path / "voiceid.json").read_text())
    meta["model"] = "some-other-model.onnx"
    (tmp_path / "voiceid.json").write_text(json.dumps(meta))
    assert not V.VoiceID(dir=tmp_path, embedder=fake_embedder).enrolled


def test_adapt_learns_only_from_confident_matches(vid):
    vid.enroll(owner_samples())
    adapted0 = np.load(vid.dir / "adapted.npy")
    x = fake_speech(123, 3.0, seed=7)
    r = vid.verify(x)
    vid.adapt(x, 0.1)  # low score: ignored
    assert np.allclose(adapted0, np.load(vid.dir / "adapted.npy"))
    vid.adapt(x, r["score"])
    assert not np.allclose(adapted0, np.load(vid.dir / "adapted.npy"))
    assert vid.status()["adapt_updates"] == 1
    # a different voice is refused even if the caller passes a high score
    before = np.load(vid.dir / "adapted.npy")
    vid.adapt(fake_speech(260, 3.0, seed=8), 0.99)
    assert np.allclose(before, np.load(vid.dir / "adapted.npy"))


def test_adapt_cannot_drift_away_from_anchor(vid):
    vid.enroll(owner_samples(f0=120))
    anchor = np.load(vid.dir / "anchor.npy")
    # a slowly creeping voice, each step close enough to be accepted
    for i in range(400):
        f0 = 120 + min(i * 0.1, 12)
        x = fake_speech(f0, 2.5, seed=i)
        r = vid.verify(x)
        vid.adapt(x, r["score"])
    prof = vid._profile
    assert float(prof @ anchor) > 0.75
    # far voice still rejected
    assert not vid.verify(fake_speech(200, 3.0, seed=1))["is_owner"]


def test_reset(vid, tmp_path):
    vid.enroll(owner_samples())
    vid.set_threshold(0.55)
    vid.reset()
    assert not vid.enrolled
    assert not (tmp_path / "anchor.npy").exists()
    assert V.VoiceID(dir=tmp_path, embedder=fake_embedder).threshold == 0.55
    assert not V.VoiceID(dir=tmp_path, embedder=fake_embedder).enrolled


def test_analyze_handles_odd_input():
    st = V.analyze(np.zeros(10, dtype=np.float32))
    assert st["speech_seconds"] == 0.0
    st = V.analyze(np.stack([fake_speech(), fake_speech()], axis=1))  # stereo
    assert st["speech_seconds"] > 1.5


def test_no_em_dash_in_source():
    src = Path(V.__file__).read_text()
    assert "\u2014" not in src


# ----------------------------------------------------------------------------
# real model with macOS voices (skipped when unavailable)

MODEL = V.DEFAULT_DIR / "models" / V.MODEL_NAME


def _say(voice, text, path):
    subprocess.run(
        ["say", "-v", voice, "--file-format=WAVE", "--data-format=LEF32@16000", "-o", str(path), text],
        check=True,
        capture_output=True,
    )
    import soundfile as sf

    x, _ = sf.read(str(path), dtype="float32")
    return x


def _real_available():
    if not MODEL.exists() or shutil.which("say") is None:
        return False
    try:
        import sherpa_onnx  # noqa: F401
        import soundfile  # noqa: F401
    except ImportError:
        return False
    return True


real = pytest.mark.skipif(not _real_available(), reason="voice ID model, sherpa-onnx or say not available")


@pytest.fixture(scope="module")
def real_setup(tmp_path_factory):
    d = tmp_path_factory.mktemp("voiceid_real")
    vid = V.VoiceID(dir=d / "data", model_path=MODEL)
    owner = [_say("Daniel", s, d / f"e{i}.wav") for i, s in enumerate(V.ENROLL_SENTENCES[:5])]
    test_text = "Can you move my three o'clock meeting to Thursday?"
    clips = {v: _say(v, test_text, d / f"t_{v}.wav") for v in ("Daniel", "Samantha", "Karen", "Rishi")}
    return vid, owner, clips


@real
def test_real_owner_accepted_others_rejected(real_setup):
    vid, owner, clips = real_setup
    r = vid.enroll(owner)
    assert r["ok"], r["message"]
    me = vid.verify(clips["Daniel"])
    assert me["is_owner"] and me["score"] > 0.7, me
    for v in ("Samantha", "Karen", "Rishi"):
        o = vid.verify(clips[v])
        assert not o["is_owner"], (v, o)


@real
def test_real_latency(real_setup):
    vid, owner, clips = real_setup
    if not vid.enrolled:
        vid.enroll(owner)
    x = np.tile(clips["Daniel"], 3)[: 3 * SR]
    vid.verify(x)  # warm up
    ts = []
    for _ in range(10):
        t = time.perf_counter()
        vid.verify(x)
        ts.append(time.perf_counter() - t)
    assert statistics.median(ts) < 0.05, ts


def test_threshold_override_for_barge_in(vid):
    vid.enroll(owner_samples())
    assert vid.barge_in_threshold < vid.threshold
    x = fake_speech(121, 1.0, seed=5)
    score = vid.verify(x)["score"]
    assert vid.verify(x, threshold=score + 0.01)["is_owner"] is False
    assert vid.verify(x, threshold=score - 0.01)["is_owner"] is True
