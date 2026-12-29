"""The local models: the catalog, where each lives, checking and installing and removing one, and choosing which one to use."""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable
from novakit.voice.listen import engines_base


# ----------------------------------------------------------------------------- the catalog
@dataclass(frozen=True)
class LocalModel:
    spec: str
    folder: str
    repo: str
    revision: str
    files: dict          # saved name: (name in the repo, bytes, sha256)
    runtime: str         # "mlx" (parakeet-mlx), "fluid" (parakeet-mlx through the model's own loader) or "onnx"
    kind: str = ""       # onnx-asr's model type
    variant: str = ""    # onnx-asr's file suffix
    languages: tuple = ()     # () detects; else must be told one of these (onnx) or only knows these (mlx)
    note: str = ""
    size: str = ""


MODELS: dict[str, LocalModel] = {
    # Fluid Speech Pro: measured on bench/stt_eval.py (576 clips), 8-bit with clean mode: WER 7.2% against
    # parakeet-v2's 7.8%, short commands 4.7% against 37.5%, 35 ms a clip against 53 ms.
    "fluid-pro": LocalModel(
        "fluid-pro", "fluid-speech-pro-mlx", "FluidVoice-Labs/fluid-speech-pro-mlx",
        "aeb1d4e43487586b15d86c0a1dd4511e1cf6b7a0",
        {"config.json": ("config.json", 130721, "c79978692bc5c24bcbfa07032fa4ba75de3846b6cd86ee630673158671312b69"),
         "fluid_speech_mlx.py": ("fluid_speech_mlx.py", 7958,
                                 "a895beec91f927837e48e1db8824dc1d226a29847e053cbf1f85118919a15559"),
         "LICENSE": ("LICENSE", 18657, "9ba9550ad48438d0836ddab3da480b3b69ffa0aac7b7878b5a0039e7ab429411"),
         "NOTICE": ("NOTICE", 451, "fb46bca8b337792a755ec6c77e0e33ebd27d181f46540e4b88382d179942625c"),
         "clean-mode.safetensors": ("clean-mode.safetensors", 55107376,
                                    "2cb0b3db9a4458f32055cb38e14b9578409e674dc620d4b68afab58ef99afa4d"),
         "model.8bit.safetensors": ("model.8bit.safetensors", 751204956,
                                    "2a09ae3033356b3acd9b782da5183f80609806169e10629dcc38bca766a98ca7")},
        "fluid", languages=engines_base.PARAKEET_V3_LANGS,
        note="25 European languages, the most accurate here, also for short commands. Small and quick.",
        size="810 MB"),
    "parakeet-v2": LocalModel(
        "parakeet-v2", "parakeet-tdt-0.6b-v2-mlx", "mlx-community/parakeet-tdt-0.6b-v2",
        "8ae155301e23d820d82aa60d24817c900e69e487",
        {"config.json": ("config.json", 36176, "9bd323e60afe2615c983a5d9fc3a2c0470df2a03edf90c0f861bd59509d07264"),
         "model.safetensors": ("model.safetensors", 2471559904,
                               "b958c37a6baa6874a279108755c8f2818e27bf647d72d54800a234a421341dfe")},
        "mlx", languages=("en",), note="English only. The most accurate for English.", size="2.5 GB"),
    "parakeet-v3": LocalModel(
        "parakeet-v3", "parakeet-tdt-0.6b-v3-mlx", "mlx-community/parakeet-tdt-0.6b-v3",
        "ed2b7e8c15f9aaa0b5772e2efb986255eaef7e15",
        {"config.json": ("config.json", 244093, "f320f1292511f34ec47f513755fe20fd01dbfc09a925d42730e66059a6e1ef4c"),
         "model.safetensors": ("model.safetensors", 2508288736,
                               "05e01c7f396c298cf7d23f61da7b504adeab698f0aaeafd9c82d198625464592")},
        "mlx", languages=engines_base.PARAKEET_V3_LANGS,
        note="25 European languages; it guesses the language, so it can mishear accented English.", size="2.5 GB"),
    # Freefall's on-device catalog (local_speech.py), same pinned revisions and hashes.
    "canary-180m": LocalModel(
        "canary-180m", "canary-180m-flash-mix", "istupakov/canary-180m-flash-onnx",
        "a9b578f6113a23995e1e75224ead44db1582e74b",
        {"config.json": ("config.json", 193, "9aaa81c1b2c812b338e9ad4fbe008ce5e8f0dea54adcf7730b5409af0e494734"),
         "vocab.txt": ("vocab.txt", 53555, "2dae6fc7815f9640645e0c765522b278ee0cef49b482d91f6913e334628d3e77"),
         "decoder-model.mix.onnx": ("decoder-model.int8.onnx", 85218444,
                                    "e606b2a5560c1d6f2438c81bca47788ba2a23fa084d2175bb3671d164dc80a2a"),
         "encoder-model.mix.onnx": ("encoder-model.onnx", 497039619,
                                    "412ba7a5e2c8c4b925ac3a3d7c2447e631c4d19c7908311a0709c3db36eb051f")},
        "onnx", "nemo-conformer-aed", "mix", ("en", "de", "es", "fr"), "English, German, Spanish, French.", "580 MB"),
    "whisper-small": LocalModel(
        "whisper-small", "whisper-small-quantized", "onnx-community/whisper-small",
        "36050c46d777d46dc4b5f43f6d90574fc38f8732",
        {"config.json": ("config.json", 2227, "457854d452f17661e197d74aee12b8e74fb75ba30ebfaa7426d0d61ea1e08a18"),
         "vocab.json": ("vocab.json", 1036584, "50d6a919f0a0601d56a04eb583c780d18553aa388254ba3158eb6a00f13e2c1a"),
         "added_tokens.json": ("added_tokens.json", 34604,
                               "9715fd2243b6f06a5858b5e32950d2853f73dd5bc201aafcf76f5082a2d8acd1"),
         "encoder_model_quantized.onnx": ("onnx/encoder_model_quantized.onnx", 92326160,
                                          "a43a83f3c5361cd591cfa7c36f14b43cf7cb22f47a415cc14a8d557be800fa92"),
         "decoder_model_merged_quantized.onnx": ("onnx/decoder_model_merged_quantized.onnx", 156750845,
                                                 "ec07c3cbb64172c39791e26ee870a65ac22b458c36722bfe2776b3dbf741e0c9")},
        "onnx", "whisper", "quantized", (), "About 99 languages, including Arabic. Small and quick.", "250 MB"),
    "whisper-turbo": LocalModel(
        "whisper-turbo", "whisper-large-v3-turbo-quantized", "onnx-community/whisper-large-v3-turbo",
        "360ebcde2559d60bb474678be3c1de9ef347d01a",
        {"config.json": ("config.json", 1332, "35cd83669f75bc2867f3b3a4461850392d5e308cd6ea951c3700539883c28df1"),
         "vocab.json": ("vocab.json", 1036558, "e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387"),
         "added_tokens.json": ("added_tokens.json", 34648,
                               "3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0"),
         "encoder_model_quantized.onnx": ("onnx/encoder_model_quantized.onnx", 644822195,
                                          "d2f853dc3254fdc0079f55dd4433ea716ac98ec5574d3b475f288f2a77cebba9"),
         "decoder_model_merged_quantized.onnx": ("onnx/decoder_model_merged_quantized.onnx", 439936716,
                                                 "61481bd3be3a445d5a4b9070e8f8b2c6cc4fbbbbdc9f0e7ed048a132b8b84e0d")},
        "onnx", "whisper", "quantized", (), "About 99 languages, including Arabic. Most accurate Whisper.", "1.1 GB"),
}


ENGINES = ("auto", *MODELS, "whisper-local", "openai")
ENGINE_ALIASES = {"v2": "parakeet-v2", "v3": "parakeet-v3", "parakeet": "parakeet-v2", "english": "parakeet-v2",
                  "english-only": "parakeet-v2", "english-only-speech-model": "parakeet-v2",
                  "fluid": "fluid-pro", "fluid-speech": "fluid-pro", "fluid-speech-pro": "fluid-pro",
                  "canary": "canary-180m", "whisper": "whisper-turbo", "whisper-server": "whisper-local",
                  "local-whisper": "whisper-local", "cloud": "openai"}


def normalize_engine(value) -> str:
    v = str(value or "auto").strip().lower().replace("_", "-").replace(" ", "-")
    v = ENGINE_ALIASES.get(v, v)
    if v not in ENGINES:
        raise ValueError(f"speech engine must be one of {', '.join(ENGINES)}")
    return v


def model_dir(spec: str) -> Path:
    return engines_base.MODELS_DIR / MODELS[spec].folder


def hf_snapshot(spec: str) -> Path:
    m = MODELS[spec]
    return engines_base.HF_CACHE / ("models--" + m.repo.replace("/", "--")) / "snapshots" / m.revision


def _sizes_ok(folder: Path, m: LocalModel) -> bool:
    return all((folder / n).is_file() and (folder / n).stat().st_size == size for n, (_, size, _) in m.files.items())


def _hf_sizes_ok(spec: str) -> bool:
    m, snap = MODELS[spec], hf_snapshot(spec)
    return all((snap / remote).is_file() and (snap / remote).stat().st_size == size
               for _, (remote, size, _) in m.files.items())


def installed(spec: str) -> bool:
    """Sizes only: hashes were checked when the files were written (or by verify())."""
    if spec not in MODELS:
        return False
    return _sizes_ok(model_dir(spec), MODELS[spec]) or (MODELS[spec].runtime == "mlx" and _hf_sizes_ok(spec))


def model_path(spec: str) -> Path | None:
    """The folder to load the model from: Nova's own copy, else the pinned Hugging Face cache snapshot."""
    m = MODELS[spec]
    if _sizes_ok(model_dir(spec), m):
        return model_dir(spec)
    if m.runtime == "mlx" and _hf_sizes_ok(spec):
        return hf_snapshot(spec)
    return None


def _sha256(path: Path, progress=None, done=0, total=1) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(engines_base.CHUNK):
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(min(1.0, done / total))
    return h.hexdigest()


def verify(spec: str) -> str | None:
    """Check every file's SHA-256 where the model would load from. None when all match, else the problem."""
    folder = model_path(spec)
    if folder is None:
        return f"The speech model {spec} is not downloaded."
    for name, (remote, _, sha) in MODELS[spec].files.items():
        p = folder / (name if folder == model_dir(spec) else remote)
        if _sha256(p) != sha:
            return f"The file {name} of {spec} is not the expected one. Download it again."
    return None


_VERIFIED: dict[str, tuple] = {}


def _file_state(spec: str) -> tuple | None:
    folder = model_path(spec)
    if folder is None:
        return None
    out = [str(folder)]
    for name, (remote, _, _) in MODELS[spec].files.items():
        st = (folder / (name if folder == model_dir(spec) else remote)).stat()
        out.append((name, st.st_size, st.st_mtime_ns, st.st_ino))
    return tuple(out)


def verified(spec: str) -> bool:
    """Installed and every file's SHA-256 matches. The hashes are checked once per state of the files (size,
    time, inode) in this process, so asking again is cheap."""
    if not installed(spec):
        return False
    try:
        state = _file_state(spec)
    except OSError:
        return False
    if state is None:
        return False
    if _VERIFIED.get(spec) == state:
        return True
    if verify(spec) is not None:
        return False
    _VERIFIED[spec] = state
    return True


def install(spec: str, progress: Callable[[float], None] = lambda _: None, *,
            opener: Callable[[str], Iterable[bytes]] | None = None, copies: Iterable[Path] | None = None) -> Path:
    """Copy (from the Hugging Face cache) or download the model into Nova's models folder. A file appears
    under its name only after its hash matched, so a stopped download never looks installed."""
    if spec not in MODELS:
        raise engines_base.SpeechError(f"{spec} is not a speech model I can download.")
    m = MODELS[spec]
    folder = model_dir(spec)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise engines_base.SpeechError(f"I cannot create the speech model folder: {e.strerror or e}") from e
    total = sum(size for _, size, _ in m.files.values())
    done = 0
    opener = opener or _http_chunks
    sources_dirs = list(copies) if copies is not None else [hf_snapshot(spec)]
    for name, (remote, size, sha) in m.files.items():
        target = folder / name

        def save(chunks: Iterable[bytes], target=target, size=size, sha=sha, done=done) -> bool:
            digest, got = hashlib.sha256(), 0
            fd, tmp = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".part", dir=folder)
            part = Path(tmp)
            try:
                with os.fdopen(fd, "wb") as f:
                    for chunk in chunks:
                        got += len(chunk)
                        if got > size:
                            return False
                        f.write(chunk)
                        digest.update(chunk)
                        progress(min(1.0, (done + got) / total))
                if digest.hexdigest() != sha or got != size:
                    return False
                part.replace(target)
                return True
            finally:
                part.unlink(missing_ok=True)

        def read(path: Path) -> Iterable[bytes]:
            with path.open("rb") as f:
                while chunk := f.read(engines_base.CHUNK):
                    yield chunk

        candidates = [target, *(d / remote for d in sources_dirs)]
        try:
            ok = any(p.is_file() and p.stat().st_size == size and save(read(p)) for p in candidates)
            if not ok:
                ok = save(opener(f"https://huggingface.co/{m.repo}/resolve/{m.revision}/{remote}"))
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            if isinstance(e, OSError) and not isinstance(e, urllib.error.URLError):
                raise engines_base.SpeechError(f"I cannot save the speech model: {e.strerror or e}") from e
            raise engines_base.SpeechError(f"The download failed ({type(e).__name__}). Check the connection and try again.") from e
        if not ok:
            raise engines_base.SpeechError(f"The downloaded file {name} is not the expected one. Try again.")
        done += size
    return folder


def _http_chunks(url: str) -> Iterable[bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.4.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        while chunk := r.read(engines_base.CHUNK):
            yield chunk


def remove(spec: str) -> str:
    """Delete Nova's own copy (never the shared Hugging Face cache)."""
    import shutil
    folder = model_dir(spec)
    if not folder.exists():
        return f"{spec} has no copy in Nova's models folder."
    shutil.rmtree(folder)
    return f"Removed {spec}."


def onnx_runtime_available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("onnx_asr") is not None and importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def problem(spec: str) -> str | None:
    """Why this engine cannot run now and what to do about it, or None."""
    if spec in MODELS:
        m = MODELS[spec]
        if m.runtime == "onnx" and not onnx_runtime_available():
            return (f"The {spec} speech model needs the onnx-asr package, which Nova does not have yet. "
                    "Install it with: uv pip install --python .venv/bin/python onnx-asr onnxruntime")
        if not installed(spec):
            return f"The speech model {spec} is not downloaded. Say \"download the {spec} speech model\"."
        return None
    if spec == "openai" and not engines_base.openai_key():
        return "The OpenAI speech engine needs a key in ~/.config/voice-assistant/keys/openai."
    if spec == "whisper-local":
        return None
    return None


def resolve(engine, language) -> str:
    """The engine to run for these settings. auto: English, a Parakeet v3 language or 'any language' ->
    fluid-pro when it is installed and verified; without it English -> parakeet-v2, the others ->
    parakeet-v3. Another language -> the best installed Whisper, else fluid-pro or parakeet-v3."""
    e = normalize_engine(engine)
    if e != "auto":
        return e
    lang = engines_base.normalize_language(language)
    v3_lang = not lang or lang in engines_base.PARAKEET_V3_LANGS
    if v3_lang and verified("fluid-pro"):
        return "fluid-pro"
    if lang == "en" and installed("parakeet-v2"):
        return "parakeet-v2"
    if v3_lang:
        if installed("parakeet-v3") or not installed("parakeet-v2"):
            return "parakeet-v3"
        return "parakeet-v2"
    for w in ("whisper-turbo", "whisper-small"):
        if problem(w) is None:
            return w
    return "fluid-pro" if verified("fluid-pro") else "parakeet-v3"


# Letters of alphabets Fluid Speech Pro can slip into for accented English: Greek, Cyrillic, Arabic, CJK and Hangul.
OTHER_SCRIPT = re.compile("[\u0370-\u03ff\u0400-\u052f\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff"
                          "\ufb50-\ufdff\ufe70-\ufeff\u1100-\u11ff\u3040-\u30ff\u3400-\u4dbf"
                          "\u4e00-\u9fff\uac00-\ud7af]")


def wrong_script(text: str, language: str) -> bool:
    """True when English is set and the transcript has letters of another alphabet: the model guessed a
    language the user does not speak. Only English is checked, since the fallback model is English only."""
    return engines_base.normalize_language(language) == "en" and bool(OTHER_SCRIPT.search(text or ""))


def stays_local(spec: str) -> bool:
    return spec != "openai"


def catalog() -> list[dict]:
    """For the settings window and for speech: every engine, whether it can run, and why not."""
    out = []
    for e in ENGINES[1:]:
        m = MODELS.get(e)
        out.append({"engine": e, "installed": installed(e) if m else None, "problem": problem(e),
                    "note": m.note if m else ("A Whisper server on this Mac." if e == "whisper-local"
                                              else "OpenAI's cloud: your voice leaves the Mac."),
                    "size": m.size if m else "", "local": stays_local(e)})
    return out
