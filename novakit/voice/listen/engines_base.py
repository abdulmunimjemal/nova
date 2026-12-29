"""What every speech engine shares: the audio rate, where models live, the languages, and the error with a sentence for the person."""
from __future__ import annotations

import os
import re
from pathlib import Path
from novakit.core import paths


RATE = 16000
CHUNK = 1 << 20
MODELS_DIR = paths.DATA / "models"
HF_CACHE = Path(os.environ.get("HF_HUB_CACHE") or Path.home() / ".cache" / "huggingface" / "hub")
LOCAL_URL = "http://127.0.0.1:8178/v1"          # Freefall's default Whisper server address
# Codes the settings offer by name; any ISO 639-1 code works.
LANGUAGES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese", "ar": "Arabic",
    "hi": "Hindi", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ru": "Russian", "it": "Italian",
    "nl": "Dutch", "pl": "Polish", "tr": "Turkish", "uk": "Ukrainian", "am": "Amharic", "sv": "Swedish",
}


PARAKEET_V3_LANGS = ("bg", "hr", "cs", "da", "nl", "en", "et", "fi", "fr", "de", "el", "hu", "it", "lv", "lt",
                     "mt", "pl", "pt", "ro", "sk", "sl", "es", "sv", "ru", "uk")


_CODE = re.compile(r"^[a-z]{2,3}$")


class SpeechError(RuntimeError):
    """Speech could not be turned into text. `message` is a plain sentence for the user."""

    def __init__(self, message: str, reason: str = ""):
        super().__init__(message)
        self.message = message
        self.reason = reason or message


def normalize_language(code) -> str:
    """'es', 'ES', 'pt-BR', 'pt_BR' -> 'es', 'es', 'pt', 'pt'. '', 'auto' -> ''. Also English names."""
    raw = str(code or "").strip().lower().replace("_", "-")
    if raw in {"", "auto", "detect", "any"}:
        return ""
    for c, name in LANGUAGES.items():
        if raw == name.lower():
            return c
    base = raw.split("-", 1)[0]
    if not _CODE.match(base):
        raise ValueError(f"unknown language {code!r}: use a code such as en, ar or pt-BR, or auto")
    return base


def openai_key() -> str:
    try:
        return (paths.KEY_DIR / "openai").read_text().strip()
    except OSError:
        return os.environ.get("OPENAI_API_KEY", "").strip()
