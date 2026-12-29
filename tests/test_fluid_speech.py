"""Fluid Speech Pro as the default speech engine: catalog, default choice, the script guard, clean mode and the
loader import. Fakes only: no model loads, no audio device."""
import hashlib
import sys

import numpy as np
import pytest

from novakit.voice.listen import downloads_plan as DLplan
from novakit.voice.listen import engines as se
from novakit.voice.listen import engines_base as ENGbase
from novakit.voice.listen import engines_backends as ENGbackends
from novakit.voice.listen import engines_models as ENGmodels


def test_new_install_downloads_fluid_pro_with_hash_checks():
    item = DLplan.speech_item(DLplan.speech_spec("en"))
    assert item.id == "speech:fluid-pro" and item.model == "Fluid Speech Pro"
    m = ENGmodels.MODELS["fluid-pro"]
    assert {f.name for f in item.files} == set(m.files)
    for f in item.files:
        assert f.url == f"https://huggingface.co/{m.repo}/resolve/{m.revision}/{m.files[f.name][0]}"
        assert f.sha256 == m.files[f.name][2]
    assert DLplan.speech_spec("de") == "fluid-pro"


def _have(monkeypatch, *specs, verified=None):
    verified = specs if verified is None else verified
    monkeypatch.setattr(ENGmodels, "installed", lambda spec: spec in specs)
    monkeypatch.setattr(ENGmodels, "verified", lambda spec: spec in verified)
    monkeypatch.setattr(ENGmodels, "problem", lambda spec: None if spec in specs else "no")


def test_auto_prefers_fluid_pro_when_verified(monkeypatch):
    _have(monkeypatch, "fluid-pro", "parakeet-v2", "parakeet-v3")
    assert ENGmodels.resolve("auto", "en") == "fluid-pro"
    assert ENGmodels.resolve("auto", "de") == "fluid-pro"
    assert ENGmodels.resolve("auto", "auto") == "fluid-pro"
    assert ENGmodels.resolve("auto", "ar") == "fluid-pro"              # no Whisper installed
    assert ENGmodels.resolve("parakeet-v2", "en") == "parakeet-v2"     # an explicit choice wins


def test_existing_install_keeps_what_works(monkeypatch):
    _have(monkeypatch, "fluid-pro", "parakeet-v2", verified=())   # files present but a hash is wrong
    assert ENGmodels.resolve("auto", "en") == "parakeet-v2"
    _have(monkeypatch, "parakeet-v2")
    assert ENGmodels.resolve("auto", "en") == "parakeet-v2"


def test_verified_checks_hashes_once(monkeypatch, tmp_path):
    data = b"weights"
    m = ENGmodels.LocalModel("tiny", "tiny", "x/tiny", "rev", {"a.bin": ("a.bin", len(data), hashlib.sha256(data).hexdigest())},
                      "fluid")
    monkeypatch.setitem(ENGmodels.MODELS, "tiny", m)
    monkeypatch.setattr(ENGbase, "MODELS_DIR", tmp_path)
    (tmp_path / "tiny").mkdir()
    (tmp_path / "tiny" / "a.bin").write_bytes(data)
    calls = []
    real = ENGmodels.verify
    monkeypatch.setattr(ENGmodels, "verify", lambda spec: calls.append(spec) or real(spec))
    assert ENGmodels.verified("tiny") and ENGmodels.verified("tiny") and calls == ["tiny"]
    (tmp_path / "tiny" / "a.bin").write_bytes(b"WEIGHTS")         # same size, other bytes
    assert not ENGmodels.verified("tiny")


class _Backend:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def transcribe(self, audio, language=""):
        self.calls += 1
        return self.text


def _engine(monkeypatch, text, language="en", v2_installed=True):
    lines, made = [], []
    monkeypatch.setattr(ENGmodels, "resolve", lambda engine, language: "fluid-pro")
    monkeypatch.setattr(ENGmodels, "installed", lambda spec: v2_installed and spec == "parakeet-v2")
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


def _loader_folder(monkeypatch, tmp_path, src: bytes):
    folder = tmp_path / ENGmodels.MODELS["fluid-pro"].folder
    folder.mkdir(parents=True)
    (folder / "fluid_speech_mlx.py").write_bytes(src)
    files = dict(ENGmodels.MODELS["fluid-pro"].files)
    files["fluid_speech_mlx.py"] = ("fluid_speech_mlx.py", len(src), hashlib.sha256(src).hexdigest())
    monkeypatch.setitem(ENGmodels.MODELS, "fluid-pro", ENGmodels.LocalModel(**{**ENGmodels.MODELS["fluid-pro"].__dict__, "files": files}))
    monkeypatch.setattr(ENGbase, "MODELS_DIR", tmp_path)
    return folder


def test_loader_imported_by_path_from_the_model_folder(monkeypatch, tmp_path):
    src = b"import os\nWHERE = __file__\ndef load(folder, **kw):\n    return ('loaded', folder, kw)\n"
    folder = _loader_folder(monkeypatch, tmp_path, src)
    before = list(sys.path)
    mod = ENGbackends.load_loader("fluid-pro")
    assert mod.WHERE == str(folder / "fluid_speech_mlx.py") and mod.load("x", bits=8)[0] == "loaded"
    assert sys.path == before and "fluid_speech_mlx" not in sys.modules
    assert not (folder / "__pycache__").exists()                 # the checked bytes run, no cached copy


def test_loader_with_other_bytes_is_refused(monkeypatch, tmp_path):
    folder = _loader_folder(monkeypatch, tmp_path, b"X = 1\n")
    (folder / "fluid_speech_mlx.py").write_bytes(b"Y = 2\n")      # same size, other bytes
    with pytest.raises(se.SpeechError):
        ENGbackends.load_loader("fluid-pro")


def test_fluid_backend_needs_verified_files(monkeypatch, tmp_path):
    monkeypatch.setattr(ENGbase, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(ENGmodels, "verified", lambda spec: False)
    with pytest.raises(se.SpeechError):
        ENGbackends.FluidPro("fluid-pro")
