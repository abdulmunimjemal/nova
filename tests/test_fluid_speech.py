"""Fluid Speech Pro as the default speech engine: catalog, default choice, the script guard, clean mode and the
loader import. Fakes only: no model loads, no audio device."""
import hashlib
import re
import sys

import numpy as np
import pytest

from novakit.settings import speech as speech_settings
from novakit.voice.listen import downloads as md
from novakit.voice.listen import engines as se


def test_catalog_entry_pinned_and_hashed():
    m = se.MODELS["fluid-pro"]
    assert m.repo == "FluidVoice-Labs/fluid-speech-pro-mlx" and re.fullmatch(r"[0-9a-f]{40}", m.revision)
    assert set(m.files) == {"config.json", "fluid_speech_mlx.py", "LICENSE", "NOTICE", "clean-mode.safetensors",
                            "model.8bit.safetensors"}
    for remote, size, sha in m.files.values():
        assert isinstance(size, int) and size > 0 and re.fullmatch(r"[0-9a-f]{64}", sha) and remote
    assert m.languages == se.PARAKEET_V3_LANGS and m.runtime == "fluid" and m.size == "810 MB"
    assert "fluid-pro" in se.ENGINES and se.normalize_engine("fluid") == "fluid-pro"
    assert se.normalize_engine("english only") == "parakeet-v2"


def test_new_install_downloads_fluid_pro_with_hash_checks():
    item = md.speech_item(md.speech_spec("en"))
    assert item.id == "speech:fluid-pro" and item.model == "Fluid Speech Pro"
    m = se.MODELS["fluid-pro"]
    assert {f.name for f in item.files} == set(m.files)
    for f in item.files:
        assert f.url == f"https://huggingface.co/{m.repo}/resolve/{m.revision}/{m.files[f.name][0]}"
        assert f.sha256 == m.files[f.name][2]
    assert md.speech_spec("de") == "fluid-pro"


def _have(monkeypatch, *specs, verified=None):
    verified = specs if verified is None else verified
    monkeypatch.setattr(se, "installed", lambda spec: spec in specs)
    monkeypatch.setattr(se, "verified", lambda spec: spec in verified)
    monkeypatch.setattr(se, "problem", lambda spec: None if spec in specs else "no")


def test_auto_prefers_fluid_pro_when_verified(monkeypatch):
    _have(monkeypatch, "fluid-pro", "parakeet-v2", "parakeet-v3")
    assert se.resolve("auto", "en") == "fluid-pro"
    assert se.resolve("auto", "de") == "fluid-pro"
    assert se.resolve("auto", "auto") == "fluid-pro"
    assert se.resolve("auto", "ar") == "fluid-pro"              # no Whisper installed
    assert se.resolve("parakeet-v2", "en") == "parakeet-v2"     # an explicit choice wins


def test_existing_install_keeps_what_works(monkeypatch):
    _have(monkeypatch, "fluid-pro", "parakeet-v2", verified=())   # files present but a hash is wrong
    assert se.resolve("auto", "en") == "parakeet-v2"
    _have(monkeypatch, "parakeet-v2")
    assert se.resolve("auto", "en") == "parakeet-v2"


def test_verified_checks_hashes_once(monkeypatch, tmp_path):
    data = b"weights"
    m = se.LocalModel("tiny", "tiny", "x/tiny", "rev", {"a.bin": ("a.bin", len(data), hashlib.sha256(data).hexdigest())},
                      "fluid")
    monkeypatch.setitem(se.MODELS, "tiny", m)
    monkeypatch.setattr(se, "MODELS_DIR", tmp_path)
    (tmp_path / "tiny").mkdir()
    (tmp_path / "tiny" / "a.bin").write_bytes(data)
    calls = []
    real = se.verify
    monkeypatch.setattr(se, "verify", lambda spec: calls.append(spec) or real(spec))
    assert se.verified("tiny") and se.verified("tiny") and calls == ["tiny"]
    (tmp_path / "tiny" / "a.bin").write_bytes(b"WEIGHTS")         # same size, other bytes
    assert not se.verified("tiny")


class _Backend:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def transcribe(self, audio, language=""):
        self.calls += 1
        return self.text


def _engine(monkeypatch, text, language="en", v2_installed=True):
    lines, made = [], []
    monkeypatch.setattr(se, "resolve", lambda engine, language: "fluid-pro")
    monkeypatch.setattr(se, "installed", lambda spec: v2_installed and spec == "parakeet-v2")
    backends = {"fluid-pro": _Backend(text), "parakeet-v2": _Backend("stop")}

    def factory(spec, base_url="", clean_mode=True):
        made.append((spec, clean_mode))
        return backends[spec]
    eng = se.Engine("auto", language, factory=factory, log=lines.append)
    return eng, backends, made, lines


def test_script_guard_retries_with_v2(monkeypatch):
    eng, backends, made, lines = _engine(monkeypatch, "стоп")
    assert made == [("fluid-pro", True)]                        # v2 is not loaded up front
    assert eng.transcribe(np.zeros(1600)) == "stop"
    assert eng.transcribe(np.zeros(1600)) == "stop"
    assert [s for s, _ in made].count("parakeet-v2") == 1       # loaded once, the first time it is needed
    assert len(lines) == 2 and "parakeet-v2" in lines[0] and "стоп" not in lines[0]


def test_script_guard_keeps_text_without_v2(monkeypatch):
    eng, backends, made, lines = _engine(monkeypatch, "стоп", v2_installed=False)
    assert eng.transcribe(np.zeros(1600)) == "стоп"
    assert "parakeet-v2" not in [s for s, _ in made] and len(lines) == 1


def test_script_guard_only_for_english(monkeypatch):
    eng, backends, made, lines = _engine(monkeypatch, "привет", language="ru")
    assert eng.transcribe(np.zeros(1600)) == "привет" and not lines
    eng, backends, made, lines = _engine(monkeypatch, "open my email")
    assert eng.transcribe(np.zeros(1600)) == "open my email" and backends["parakeet-v2"].calls == 0


@pytest.mark.parametrize("text", ["стоп", "مرحبا", "你好", "こんにちは", "안녕", "γεια"])
def test_other_scripts_detected(text):
    assert se.wrong_script(text, "en") and not se.wrong_script(text, "auto")
    assert not se.wrong_script("Yes, café naïve", "en")


def test_clean_mode_setting(monkeypatch):
    assert speech_settings.DEFAULTS["speech"]["clean_mode"] is True
    assert speech_settings.validate("speech.clean_mode", "off") == (False, None)
    assert speech_settings.validate("speech.clean_mode", "on") == (True, None)
    val, err = speech_settings.validate("speech.clean_mode", "sometimes")
    assert val is None and err
    eng, backends, made, lines = _engine(monkeypatch, "hi")
    assert eng.configure("auto", "en", "", False) and made[-1] == ("fluid-pro", False)
    assert not eng.configure("auto", "en", "", False)


def _loader_folder(monkeypatch, tmp_path, src: bytes):
    folder = tmp_path / se.MODELS["fluid-pro"].folder
    folder.mkdir(parents=True)
    (folder / "fluid_speech_mlx.py").write_bytes(src)
    files = dict(se.MODELS["fluid-pro"].files)
    files["fluid_speech_mlx.py"] = ("fluid_speech_mlx.py", len(src), hashlib.sha256(src).hexdigest())
    monkeypatch.setitem(se.MODELS, "fluid-pro", se.LocalModel(**{**se.MODELS["fluid-pro"].__dict__, "files": files}))
    monkeypatch.setattr(se, "MODELS_DIR", tmp_path)
    return folder


def test_loader_imported_by_path_from_the_model_folder(monkeypatch, tmp_path):
    src = b"import os\nWHERE = __file__\ndef load(folder, **kw):\n    return ('loaded', folder, kw)\n"
    folder = _loader_folder(monkeypatch, tmp_path, src)
    before = list(sys.path)
    mod = se.load_loader("fluid-pro")
    assert mod.WHERE == str(folder / "fluid_speech_mlx.py") and mod.load("x", bits=8)[0] == "loaded"
    assert sys.path == before and "fluid_speech_mlx" not in sys.modules
    assert not (folder / "__pycache__").exists()                 # the checked bytes run, no cached copy


def test_loader_with_other_bytes_is_refused(monkeypatch, tmp_path):
    folder = _loader_folder(monkeypatch, tmp_path, b"X = 1\n")
    (folder / "fluid_speech_mlx.py").write_bytes(b"Y = 2\n")      # same size, other bytes
    with pytest.raises(se.SpeechError):
        se.load_loader("fluid-pro")


def test_fluid_backend_needs_verified_files(monkeypatch, tmp_path):
    monkeypatch.setattr(se, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(se, "verified", lambda spec: False)
    with pytest.raises(se.SpeechError):
        se.FluidPro("fluid-pro")
