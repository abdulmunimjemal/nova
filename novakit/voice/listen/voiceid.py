"""Voice ID for Nova: answer only to the user's voice.

Speaker verification, fully local. Each utterance is turned into a voiceprint
(a 512-number speaker embedding) and compared with the user's stored voiceprint
by cosine similarity.

Model: CAM++ trained on VoxCeleb, from the 3D-Speaker project
(github.com/modelscope/3D-Speaker, Apache License 2.0, code and released weights).
EER 0.65% on VoxCeleb1-O as published by 3D-Speaker. 7.2M parameters, a 29.6 MB
ONNX file re-hosted on the sherpa-onnx GitHub releases. Runtime: sherpa-onnx
(Apache 2.0), which bundles ONNX Runtime and computes the exact fbank features
the model was trained on, so there is no PyTorch dependency. Measured on an
Apple M4 Pro, CPU, 2 threads: about 18 ms per 3 s of audio.

Files in the data dir (default ~/Library/Application Support/Nova/voice/):
  models/<model>.onnx   the model, downloaded once from GitHub and checked by SHA-256
  voiceid.json          settings and stats (threshold, counts, model name, dates)
  anchor.npy            mean voiceprint from enrollment, never changes after enrollment
  adapted.npy           slowly updated running mean, fed by very confident matches
  enrollment.npy        the individual enrollment voiceprints (N x 512)
No raw audio is ever written to disk.

Usage in the listening loop:
  vid = VoiceID()
  if vid.enrolled:
      r = vid.verify(utterance)          # about 20 ms for a few seconds of speech
      if not r["is_owner"]: ignore it
      else: vid.adapt(utterance, r["score"])   # in the background; ignores weak matches
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from novakit.core import paths

SAMPLE_RATE = 16000

DEFAULT_DIR = paths.DATA / "voice"

MODEL_NAME = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/" + MODEL_NAME
)
MODEL_SHA256 = "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"

# Calibrated on 15 synthetic voices (2 Caramel-2 voices, 13 macOS voices), 5-sample
# enrollment, with reverb and noise added to both enrollment and test to mimic a
# real room. Owner scores: median 0.79, 5th percentile 0.59. Other voices: median
# 0.10, 99th percentile 0.53. At 0.45 the enrolled voice was accepted 98.3% of the time and
# other voices rejected 98.4% (equal error rate 1.7% sits at 0.448); nearly all
# wrong accepts came from pairs of voices built by the same speech engine. We lean
# a little towards the user because a tired, excited or hoarse real voice varies
# more than synthetic speech, and adapt() pulls the user's scores up over time.
DEFAULT_THRESHOLD = 0.45
# Scores within this distance of the threshold are reported as not confident.
CONFIDENCE_MARGIN = 0.10
# adapt() only learns from utterances at least this far above the threshold.
ADAPT_MARGIN = 0.20
# For barge-in on the first ~1 s of speech, use a lower threshold: one second
# carries less voice evidence, so owner scores drop (median 0.55 in tests).
BARGE_IN_OFFSET = 0.15
# Below this much speech, a decision is never reported as confident.
MIN_CONFIDENT_SECONDS = 1.0
# Running-mean cap: after this many updates, each new utterance moves the
# adapted voiceprint by at most 1/ADAPT_CAP.
ADAPT_CAP = 100
# The voiceprint used for scoring is always this share anchor (enrollment).
ANCHOR_WEIGHT = 0.5
# Only this much voiced audio is embedded, to bound latency on long utterances.
MAX_EMBED_SECONDS = 8.0

# Enrollment sample checks.
ENROLL_MIN_SPEECH_SECONDS = 1.5
ENROLL_MIN_SAMPLES = 3
ENROLL_MIN_SNR_DB = 12.0
ENROLL_MIN_LEVEL_DB = -45.0
ENROLL_MAX_CLIP_FRACTION = 0.01
# An enrollment sample whose average similarity to the others is below this
# is treated as a different voice or a bad take.
ENROLL_MIN_CONSISTENCY = 0.45

ENROLL_SENTENCES = [
    "Hey Nova, what does my calendar look like for the rest of today?",
    "I usually start the morning with coffee and a quick look at my email.",
    "Remind me to call the bank tomorrow afternoon, before they close at five.",
    "The quick brown fox jumps over the lazy dog, then naps in the warm sun.",
    "Could you read me the latest message from the team and draft a short reply?",
    "My favourite way to relax is a long walk, some music, and no notifications.",
]

_FRAME = 400  # 25 ms
_HOP = 160  # 10 ms


# ----------------------------------------------------------------------------
# Audio helpers


def _as_mono_f32(audio) -> np.ndarray:
    x = np.asarray(audio)
    if x.ndim > 1:
        # (n, channels) or (channels, n): average the short axis
        x = x.mean(axis=1 if x.shape[0] > x.shape[1] else 0)
    x = x.astype(np.float32, copy=False)
    if x.size and not np.all(np.isfinite(x)):
        x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
    return x


def _frame_db(x: np.ndarray) -> np.ndarray:
    if len(x) < _FRAME:
        if len(x) == 0:
            return np.zeros(0, dtype=np.float32)
        x = np.pad(x, (0, _FRAME - len(x)))
    n = 1 + (len(x) - _FRAME) // _HOP
    idx = np.arange(_FRAME)[None, :] + _HOP * np.arange(n)[:, None]
    rms = np.sqrt(np.mean(x[idx].astype(np.float64) ** 2, axis=1) + 1e-12)
    return (20.0 * np.log10(rms + 1e-10)).astype(np.float32)


def analyze(audio) -> dict:
    """Cheap signal stats: total and voiced seconds, level, SNR estimate, clipping.

    Also returns 'voiced', the audio with long silences removed (edges trimmed,
    gaps over about 0.2 s squeezed out), which is what gets embedded.
    """
    x = _as_mono_f32(audio)
    out = {
        "seconds": len(x) / SAMPLE_RATE,
        "speech_seconds": 0.0,
        "level_db": -120.0,
        "snr_db": 0.0,
        "clip_fraction": 0.0,
        "voiced": x[:0],
    }
    if len(x) < _FRAME:
        return out
    db = _frame_db(x)
    floor = float(np.percentile(db, 10))
    peak = float(np.percentile(db, 95))
    thr = max(floor + max(6.0, 0.25 * (peak - floor)), -60.0)
    voiced = db > thr
    # widen each voiced frame by 100 ms both ways so word edges survive
    pad = 10
    if voiced.any():
        k = np.ones(2 * pad + 1, dtype=np.int32)
        wide = np.convolve(voiced.astype(np.int32), k, mode="same") > 0
    else:
        wide = voiced
    keep = np.repeat(wide, _HOP)
    keep = np.concatenate([keep, np.full(max(0, len(x) - len(keep)), bool(wide[-1]))])[: len(x)]
    out["speech_seconds"] = float(voiced.sum()) * _HOP / SAMPLE_RATE
    out["level_db"] = peak
    out["snr_db"] = peak - floor
    out["clip_fraction"] = float(np.mean(np.abs(x) >= 0.99))
    out["voiced"] = x[keep]
    return out


def sample_problem(st: dict) -> Optional[str]:
    """Why a voice cannot be learned from a recording with these stats (analyze), to follow "That" or "Recording 2"; None: it can."""
    if st["level_db"] < ENROLL_MIN_LEVEL_DB:
        return "was too quiet. Please move closer to the microphone."
    if st["snr_db"] < ENROLL_MIN_SNR_DB:
        return "had too much background noise. Please try somewhere quieter."
    if st["speech_seconds"] < ENROLL_MIN_SPEECH_SECONDS:
        return f"was too short, about {st['speech_seconds']:.1f} seconds of speech. Please read the whole sentence."
    if st["clip_fraction"] > ENROLL_MAX_CLIP_FRACTION:
        return "was too loud and distorted. Please speak a little softer or move back."
    return None


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


# ----------------------------------------------------------------------------
# Model


def ensure_model(models_dir: Optional[Path] = None, url: str = MODEL_URL) -> Path:
    """Return the model path, downloading it once from GitHub if missing."""
    models_dir = Path(models_dir or (DEFAULT_DIR / "models"))
    path = models_dir / MODEL_NAME
    if path.exists():
        return path
    models_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(models_dir), suffix=".part")
    os.close(fd)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "curl/8.4.0"})
        h = hashlib.sha256()
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
        if h.hexdigest() != MODEL_SHA256:
            raise RuntimeError("The voice ID model download was corrupted. Please try again.")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def _drop_outlier(per: list, good: list):
    """Each sample should sound like the others: drops the single worst when it is clearly off (marking it in
    per). Returns (the samples kept, their mean agreement or None)."""
    consistency = None
    if len(good) >= 2:
        E = np.stack([e for _, e in good])
        sim = E @ E.T
        k = len(good)
        mean_other = (sim.sum(1) - 1.0) / (k - 1)
        if k >= 3:
            worst = int(np.argmin(mean_other))
            # drop at most the single worst, and only if clearly off
            if mean_other[worst] < ENROLL_MIN_CONSISTENCY or (
                mean_other[worst] < np.median(mean_other) - 0.2
            ):
                i = good[worst][0]
                per[i]["ok"] = False
                per[i]["problem"] = (
                    f"Recording {i + 1} sounded different from the others, maybe another voice "
                    "or background talk. Please record it again."
                )
                good.pop(worst)
                E = np.delete(E, worst, axis=0)
                sim = E @ E.T
                k = len(good)
        consistency = float((sim.sum() - k) / (k * (k - 1))) if k >= 2 else None
    return good, consistency


class _Embedder:
    """CAM++ through sherpa-onnx. Thread safe (one compute at a time)."""

    def __init__(self, model_path: Path, num_threads: int = 2):
        import sherpa_onnx

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path), num_threads=num_threads, provider="cpu"
        )
        self._ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.dim = self._ex.dim
        self._lock = threading.Lock()

    def __call__(self, x: np.ndarray) -> Optional[np.ndarray]:
        with self._lock:
            s = self._ex.create_stream()
            s.accept_waveform(SAMPLE_RATE, x)
            s.input_finished()
            if not self._ex.is_ready(s):
                return None
            return np.asarray(self._ex.compute(s), dtype=np.float32)


# ----------------------------------------------------------------------------
# VoiceID


class VoiceID:
    """Owner voice verification. Safe to share between threads."""

    def __init__(
        self,
        dir: Optional[os.PathLike] = None,
        model_path: Optional[os.PathLike] = None,
        embedder: Optional[Callable[[np.ndarray], Optional[np.ndarray]]] = None,
        num_threads: int = 2,
    ):
        self.dir = Path(dir) if dir else DEFAULT_DIR
        self._model_path = Path(model_path) if model_path else None
        self._embedder = embedder
        self._num_threads = num_threads
        self._lock = threading.RLock()
        self._last: tuple[bytes, np.ndarray] | None = None
        self._meta: dict = {}
        self._anchor: Optional[np.ndarray] = None
        self._adapted: Optional[np.ndarray] = None
        self._profile: Optional[np.ndarray] = None
        self._load()

    # -- storage ------------------------------------------------------------

    @property
    def _json(self) -> Path:
        return self.dir / "voiceid.json"

    def _model_id(self) -> str:
        return "custom" if self._embedder is not None and self._model_path is None else MODEL_NAME

    def _load(self) -> None:
        with self._lock:
            self._meta = {"threshold": DEFAULT_THRESHOLD}
            self._anchor = self._adapted = self._profile = None
            try:
                meta = json.loads(self._json.read_text())
            except (OSError, ValueError):
                return
            self._meta.update(meta)
            if meta.get("model") != self._model_id():
                return  # voiceprint from another model: treat as not enrolled
            try:
                self._anchor = _unit(np.load(self.dir / "anchor.npy"))
                self._adapted = _unit(np.load(self.dir / "adapted.npy"))
            except (OSError, ValueError):
                self._anchor = self._adapted = None
                return
            self._update_profile()

    def _update_profile(self) -> None:
        self._profile = _unit(ANCHOR_WEIGHT * self._anchor + (1.0 - ANCHOR_WEIGHT) * self._adapted)

    def _save_meta(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._json.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._meta, indent=2))
        os.replace(tmp, self._json)

    def _save_npy(self, name: str, arr: np.ndarray) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / (name + ".tmp.npy")
        np.save(tmp, np.asarray(arr, dtype=np.float32))
        os.replace(tmp, self.dir / name)

    # -- model --------------------------------------------------------------

    def _get_embedder(self):
        with self._lock:
            if self._embedder is None:
                path = self._model_path or ensure_model(self.dir / "models")
                self._embedder = _Embedder(Path(path), self._num_threads)
            return self._embedder

    def warm_up(self) -> None:
        """Load the model (and download it if needed) ahead of the first utterance."""
        emb = self._get_embedder()
        emb(np.zeros(SAMPLE_RATE, dtype=np.float32))

    @property
    def at_hand(self) -> bool:
        """Does embed work without a download?"""
        return self._embedder is not None or (self._model_path or self.dir / "models" / MODEL_NAME).exists()

    def embed(self, audio) -> tuple[Optional[np.ndarray], dict]:
        """Return (unit voiceprint or None if too little speech, signal stats)."""
        st = analyze(audio)
        v = st.pop("voiced")
        if len(v) < int(0.3 * SAMPLE_RATE):
            return None, st
        v = v[: int(MAX_EMBED_SECONDS * SAMPLE_RATE)]
        e = self._get_embedder()(v)
        if e is None or not np.all(np.isfinite(e)) or float(np.linalg.norm(e)) == 0.0:
            return None, st
        return _unit(e), st

    # -- public API -----------------------------------------------------------

    @property
    def enrolled(self) -> bool:
        return self._profile is not None

    @property
    def threshold(self) -> float:
        return float(self._meta.get("threshold", DEFAULT_THRESHOLD))

    @property
    def barge_in_threshold(self) -> float:
        """Threshold to use with verify(first_second, threshold=...) during barge-in."""
        return max(0.05, self.threshold - BARGE_IN_OFFSET)

    def status(self) -> dict:
        with self._lock:
            return {
                "enrolled": self.enrolled,
                "threshold": self.threshold,
                "enrolled_at": self._meta.get("enrolled_at"),
                "samples": self._meta.get("samples", 0),
                "adapt_updates": self._meta.get("adapt_updates", 0),
                "quality": self._meta.get("quality"),
            }

    def enroll(self, samples: list) -> dict:
        """Build the user's voiceprint from about 5 recordings of 3 to 6 s each.

        Returns dict(ok, message, quality). Replaces any earlier voiceprint only on
        success. Raw audio is never stored.
        """
        per, good = self._vet_samples(samples)
        good, consistency = _drop_outlier(per, good)

        problems = [p["problem"] for p in per if p["problem"]]
        if consistency is not None and consistency < ENROLL_MIN_CONSISTENCY:
            label = "poor"
        elif consistency is not None and consistency >= 0.65:
            label = "good"
        else:
            label = "okay"
        quality = {
            "score": None if consistency is None else round(consistency, 3),
            "label": label,
            "accepted": len(good),
            "rejected": len(per) - len(good),
            "samples": per,
        }
        if len(good) < ENROLL_MIN_SAMPLES or label == "poor":
            need = ENROLL_MIN_SAMPLES - len(good)
            msg = "I could not learn your voice yet. "
            if need > 0:
                msg += f"I need {need} more good recording{'s' if need != 1 else ''}. "
            elif label == "poor":
                msg += "The recordings did not sound like the same person. "
            if problems:
                msg += " ".join(problems[:3])
            return {"ok": False, "message": msg.strip(), "quality": quality}

        self._store_enrollment(good, quality)
        msg = f"Got it, I learned your voice from {len(good)} recordings."
        if problems:
            msg += " I skipped some: " + " ".join(problems[:2])
        return {"ok": True, "message": msg, "quality": quality}

    def _vet_samples(self, samples: list):
        """Check each recording and embed the good ones: (the report for each, [(index, embedding)])."""
        per = []
        good: list[tuple[int, np.ndarray]] = []
        for i, s in enumerate(samples or []):
            n = i + 1
            st = analyze(s)
            info = {
                "sample": n,
                "seconds": round(st["seconds"], 2),
                "speech_seconds": round(st["speech_seconds"], 2),
                "snr_db": round(st["snr_db"], 1),
                "ok": False,
                "problem": None,
            }
            per.append(info)
            why = sample_problem(st)
            info["problem"] = why and f"Recording {n} {why}"
            if info["problem"]:
                continue
            e, _ = self.embed(s)
            if e is None:
                info["problem"] = f"I could not hear a clear voice in recording {n}. Please try it again."
                continue
            info["ok"] = True
            good.append((i, e))
        return per, good

    def _store_enrollment(self, good: list, quality: dict) -> None:
        """Keep the voiceprint (embeddings, anchor, meta) and switch to it."""
        E = np.stack([e for _, e in good])
        anchor = _unit(E.mean(0))
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self._lock:
            self._save_npy("enrollment.npy", E)
            self._save_npy("anchor.npy", anchor)
            self._save_npy("adapted.npy", anchor)
            self._meta.update(
                {
                    "model": self._model_id(),
                    "enrolled_at": now,
                    "updated_at": now,
                    "samples": len(good),
                    "adapt_count": len(good),
                    "adapt_updates": 0,
                    "quality": quality["score"],
                    "threshold": self.threshold,
                }
            )
            self._save_meta()
            self._anchor = anchor
            self._adapted = anchor.copy()
            self._update_profile()
            self._last = None

    def verify(self, audio, threshold: Optional[float] = None) -> dict:
        """Is this the user? Returns dict(is_owner, score, confident, ...).

        threshold overrides the stored one for this call (for example
        barge_in_threshold on the first second of speech).

        Extra keys: speech_seconds, enrolled. When not enrolled, voice ID is off:
        is_owner True, confident False. With under ~1 s of speech the answer is
        never confident; the caller decides (see the module notes).
        """
        x = _as_mono_f32(audio)
        if not self.enrolled:
            return {"is_owner": True, "score": 0.0, "confident": False, "speech_seconds": 0.0, "enrolled": False}
        e, st = self.embed(x)
        secs = round(st["speech_seconds"], 2)
        if e is None:
            return {"is_owner": False, "score": 0.0, "confident": False, "speech_seconds": secs, "enrolled": True}
        with self._lock:
            score = float(np.dot(e, self._profile))
            self._last = (self._key(x), e)
        thr = self.threshold if threshold is None else float(threshold)
        confident = secs >= MIN_CONFIDENT_SECONDS and abs(score - thr) >= CONFIDENCE_MARGIN
        return {
            "is_owner": score >= thr,
            "score": round(score, 4),
            "confident": bool(confident),
            "speech_seconds": secs,
            "enrolled": True,
        }

    @staticmethod
    def _key(x: np.ndarray) -> bytes:
        return hashlib.blake2b(np.ascontiguousarray(x).tobytes(), digest_size=16).digest()

    def adapt(self, audio, score: float) -> None:
        """Learn from a very confident owner match, slowly.

        Only acts when score is at least ADAPT_MARGIN above the threshold, the
        utterance has at least 2 s of speech, and it also matches the original
        enrollment anchor by that margin. The adapted voiceprint is a running mean
        capped at ADAPT_CAP, and scoring always uses half anchor, half adapted, so
        the voiceprint cannot drift towards another person.
        """
        if not self.enrolled or score < self.threshold + ADAPT_MARGIN:
            return
        x = _as_mono_f32(audio)
        key = self._key(x)
        with self._lock:
            last = self._last
        if last is not None and last[0] == key:
            e = last[1]
            secs = analyze(x)["speech_seconds"]
        else:
            e, st = self.embed(x)
            secs = st["speech_seconds"]
            if e is None:
                return
        if secs < 2.0:
            return
        with self._lock:
            if self._anchor is None:            # forgotten in the meantime
                return
            if float(np.dot(e, self._anchor)) < self.threshold + ADAPT_MARGIN:
                return
            if float(np.dot(e, self._profile)) < self.threshold + ADAPT_MARGIN:
                return
            n = min(int(self._meta.get("adapt_count", 1)) + 1, ADAPT_CAP)
            self._adapted = _unit(self._adapted + (e - self._adapted) / n)
            self._meta["adapt_count"] = n
            self._meta["adapt_updates"] = int(self._meta.get("adapt_updates", 0)) + 1
            self._meta["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._update_profile()
            self._save_npy("adapted.npy", self._adapted)
            self._save_meta()
            self._last = None

    def reset(self) -> None:
        """Forget the user's voice (keeps the downloaded model and the threshold)."""
        with self._lock:
            for name in ("anchor.npy", "adapted.npy", "enrollment.npy"):
                try:
                    (self.dir / name).unlink()
                except FileNotFoundError:
                    pass
            thr = self.threshold
            self._meta = {"threshold": thr}
            if self.dir.exists():
                self._save_meta()
            self._anchor = self._adapted = self._profile = None
            self._last = None


__all__ = ["VoiceID", "ENROLL_SENTENCES", "DEFAULT_THRESHOLD", "ensure_model", "analyze"]
