"""What to download: the limits, one file and one item, the plans for each model, the disk check, and the list of pieces already done."""
from __future__ import annotations

import errno
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from novakit.brain.decide import d1
from novakit.brain.decide import mlx_backend as MB
from novakit.voice.listen import engines_models as ENGmodels
from novakit.voice.listen import voiceid
from novakit.voice.speak import pocket


CHUNK = 1 << 20
PIECE = 16 << 20                  # bytes per range request
SMALL_FILE = 32 << 20             # files under this use one connection
DEFAULT_CONNECTIONS, MAX_CONNECTIONS = 8, 16
TIMEOUT_S = 20                    # a connection silent this long counts as dropped (also after the Mac sleeps)
RETRY_FIRST, RETRY_MAX = 1.0, 30.0
MAX_REFRESH = 3                   # new signed addresses in a row that are still refused: the refusal is real
SAVE_EVERY_S = 2.0                # the list is written down at least this often while bytes arrive
SPEED_WINDOW_S = 3.0
UA = "curl/8.4.0"
WAITING = "Waiting for the internet. The download carries on by itself."
PAUSED = "Download paused. It will carry on where it stopped."
VOICEID_BYTES = 29596979
DISK_MARGIN = 1.10          # keep 10% more free than the download needs


class DownloadError(RuntimeError):
    """A plain sentence for the user."""


@dataclass(frozen=True)
class File:
    name: str
    url: str
    size: int
    sha256: str


@dataclass
class Item:
    id: str
    name: str
    purpose: str
    dest: Path
    files: list = field(default_factory=list)
    also_ok: Callable[[], bool] | None = None    # installed elsewhere (the Hugging Face cache)
    model: str = ""                              # the model's own name, for setup ("Parakeet v2")
    kind: str = ""                               # what it does, plain words ("speech recognition")

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    def installed(self) -> bool:
        if self.also_ok is not None:
            try:
                if self.also_ok():
                    return True
            except Exception:
                pass
        return all((self.dest / f.name).is_file() and (self.dest / f.name).stat().st_size == f.size
                   for f in self.files)

    def have_bytes(self) -> int:
        """Bytes already here: finished files plus the complete pieces of partial downloads."""
        n = 0
        for f in self.files:
            p = self.dest / f.name
            if p.is_file() and p.stat().st_size == f.size:
                n += f.size
            else:
                n += covered(done_ranges(f, self.dest))
        return n

    def view(self) -> dict:
        inst = self.installed()
        have = self.size if inst else self.have_bytes()
        return {"id": self.id, "name": self.name, "model": self.model or self.name, "kind": self.kind,
                "purpose": self.purpose, "bytes": self.size,
                "size": human(self.size), "installed": inst, "have": have, "resumable": 0 < have < self.size}


def human(n: int) -> str:
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return (f"{n:.0f} {unit}" if unit in ("bytes", "KB", "MB") else f"{n:.1f} {unit}")
        n /= 1000
    return f"{n:.1f} TB"


# ------------------------------------------------------------------------------------------ catalog
def speech_item(spec: str = "fluid-pro") -> Item:
    m = ENGmodels.MODELS[spec]
    files = [File(name, f"https://huggingface.co/{m.repo}/resolve/{m.revision}/{remote}", size, sha)
             for name, (remote, size, sha) in m.files.items()]
    model = "Fluid Speech Pro" if spec == "fluid-pro" else "Parakeet " + spec.rsplit("-", 1)[-1]
    return Item(f"speech:{spec}", f"Speech recognizer ({model})",
                "Turns your voice into text on this Mac. " + m.note, ENGmodels.model_dir(spec), files,
                also_ok=lambda: ENGmodels.installed(spec), model=model, kind="speech recognition")


def voice_item(dest: Path | None = None) -> Item:
    files = [File(n, f"https://huggingface.co/{repo}/resolve/{rev}/{there}", size, sha)
             for n, (repo, rev, there, size, sha) in pocket.FILES.items()]
    return Item("voice:pocket-tts", "Nova's voice (Pocket TTS)", "Speaks Nova's replies on this Mac, no internet needed.",
                Path(dest or pocket.DIR), files, model="Pocket TTS", kind="voice")


def voiceid_item(dest: Path | None = None) -> Item:
    return Item("voiceid", "Voice ID model", "Lets Nova answer only to your voice. Runs on this Mac.",
                Path(dest or (voiceid.DEFAULT_DIR / "models")),
                [File(voiceid.MODEL_NAME, voiceid.MODEL_URL, VOICEID_BYTES, voiceid.MODEL_SHA256)],
                model="Voice ID", kind="knows it is you")


def speech_spec(language: str = "en") -> str:
    """The speech model a new install downloads: fluid-pro for English and its other 24 languages (and for any
    language: it is the same family as parakeet-v3, smaller and more accurate)."""
    return "fluid-pro"


def decider_item(dest: Path | None = None) -> Item:
    files = [File(n, f"https://huggingface.co/{d1.REPO}/resolve/{d1.REVISION}/{n}", size, sha)
             for n, (size, sha) in d1.FILES.items()]
    return Item("decider:d1", "Decision model (d1-2B)", "Decides on this Mac, in a blink, what your words mean and does small steps.",
                Path(dest or d1.DIR), files, also_ok=None if dest else _d1_elsewhere, model="d1-2B", kind="quick decisions")


def _d1_elsewhere() -> bool:
    try:
        return bool(MB.local_model_path(d1.REPO))
    except FileNotFoundError:
        return False


def plan(language: str = "en") -> list[Item]:
    """What runs on this Mac: speech recognition, the voice, the decision model and voice ID."""
    return [speech_item(speech_spec(language)), voice_item(), decider_item(), voiceid_item()]


def disk_free(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def disk_check(items: list[Item], free: Callable[[Path], int] = disk_free) -> dict:
    """Bytes still to fetch, bytes free, and whether that fits with a 10% margin."""
    need = sum(max(0, it.size - it.have_bytes()) for it in items if not it.installed())
    avail = free(items[0].dest) if items else 0
    ok = need == 0 or avail >= need * DISK_MARGIN
    msg = "" if ok else (f"Nova needs {human(int(need * DISK_MARGIN))} free and this Mac has {human(avail)}. "
                         "Free some space (Settings > General > Storage), then try again.")
    return {"need": need, "need_text": human(need), "free": avail, "free_text": human(avail), "ok": ok, "message": msg}


# ------------------------------------------------------------------------------------------ resume list
def merge(ranges) -> list[tuple[int, int]]:
    """Byte ranges [start, end) sorted, with touching and overlapping ones joined."""
    out: list[list[int]] = []
    for a, b in sorted((int(a), int(b)) for a, b in ranges if b > a):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def covered(ranges) -> int:
    return sum(b - a for a, b in ranges)


def missing(done, size: int) -> list[tuple[int, int]]:
    gaps, at = [], 0
    for a, b in merge(done):
        if a > at:
            gaps.append((at, a))
        at = max(at, b)
    if at < size:
        gaps.append((at, size))
    return gaps


def pieces(gaps, piece: int) -> list[tuple[int, int]]:
    return [(a, min(a + piece, b)) for g0, b in gaps for a in range(g0, b, piece)]


def _paths(f: File, dest: Path) -> tuple[Path, Path, Path]:
    return dest / f.name, dest / (f.name + ".part"), dest / (f.name + ".part.json")


def _read_list(side: Path, f: File) -> list | None:
    """The complete ranges from "<name>.part.json", or None when it is unreadable or for another file."""
    try:
        d = json.loads(side.read_text())
        if d.get("size") != f.size or d.get("sha256") != f.sha256:
            return None
        return merge((a, b) for a, b in d.get("done", []) if 0 <= int(a) < int(b) <= f.size)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def done_ranges(f: File, dest: Path) -> list[tuple[int, int]]:
    """What of f its .part already holds: the list's ranges, or for a .part from before the list (written
    front to back) its whole pieces from the start."""
    _, part, side = _paths(f, dest)
    if not part.is_file():
        return []
    if side.is_file():
        return _read_list(side, f) or []
    n = part.stat().st_size
    if n > f.size:
        return []
    k = n if n == f.size else (n // PIECE) * PIECE
    return [(0, k)] if k else []


def _write_list(side: Path, f: File, done) -> None:
    tmp = side.with_name(side.name + ".tmp")
    tmp.write_text(json.dumps({"size": f.size, "sha256": f.sha256, "piece": PIECE,
                               "done": [list(r) for r in merge(done)]}))
    os.replace(tmp, side)


class _Halted(Exception):
    """Cancel or another worker's failure stopped a wait."""


def _disk_error(f: File, e: OSError) -> DownloadError:
    if e.errno in (errno.ENOSPC, errno.EDQUOT):
        return DownloadError(f"This Mac ran out of space while downloading {f.name}. Free some space "
                             "(Settings > General > Storage), then try again; it will carry on.")
    return DownloadError(f"Nova could not write {f.name} ({e.strerror or type(e).__name__}).")
