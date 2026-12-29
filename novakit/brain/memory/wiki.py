"""Nova's linked pages: plain Markdown files that a person, Nova and any other agent can read.

    index.md   one line for each page: link, what it is, date. Read this first
    log.md     what was added or changed, and when
    <folder>/<page>.md, for example meetings/, people/, projects/; raw/ holds sources and is not in the index

Every fact on a page points to the page it came from with a normal relative link, so facts can be checked and go away with
their source. What a person writes into a page stays there: Nova keeps a copy of what it wrote itself (.written/) and puts
the difference into each new version. Beside the short sections of memory.py, which are always loaded; these are opened when
they are needed."""
from __future__ import annotations

import fcntl
import os
import re
import threading
from contextlib import contextmanager
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath

from novakit.core import atomic
from novakit.brain.memory.threats import threat_reason
from novakit.brain.memory.words import ScrubReport
from novakit.safety import redact

INDEX, LOG, WRITTEN = "index.md", "log.md", ".written"
MAX_READ = 24_000                                     # characters of a page for the model
_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")      # a Markdown link


def slug(name: str) -> str:
    """A file name for any language."""
    return re.sub(r"[\W_]+", "-", name.casefold()).strip("-")[:60] or "page"


def merge(base: str, mine: str, new: str) -> tuple[str, set[str]]:
    """(new with what a person changed between base and mine, the lines that are the person's own)"""
    a, b, out = base.splitlines(), mine.splitlines(), new.splitlines()
    gone, own = [], set()
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, False).get_opcodes():
        if tag != "equal":
            gone += a[i1:i2]
            own.update(range(j1, j2))
    for line in gone:
        if line.strip() and line in out:
            out.remove(line)
    at = 0
    for j, line in enumerate(b):
        if line.strip() and line in out:
            at = max(at, out.index(line) + 1)
        elif j in own and line.strip():
            out.insert(at, line)
            at += 1
    return "\n".join(out).strip() + "\n", {b[j] for j in own if b[j].strip()}


class Wiki:
    def __init__(self, dir: str | Path):
        self.dir = Path(dir)
        self._lock, self._depth = threading.RLock(), 0

    # ---- files
    def path(self, rel: str) -> Path:
        """The file of a page. ValueError when it is not one of ours."""
        p = PurePosixPath(rel)
        if p.is_absolute() or p.suffix != ".md" or any(x.startswith(".") for x in p.parts):
            raise ValueError(f"{rel} is not a page.")
        return self.dir / p

    def rel(self, path: str | Path) -> str:
        return Path(path).relative_to(self.dir).as_posix()

    def read(self, rel: str) -> str:
        try:
            return self.path(rel).read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def pages(self) -> list[str]:
        """Every page but the index, the log and the sources."""
        return sorted(r for r in (self.rel(p) for p in self.dir.glob("*/*.md")) if not r.startswith((".", "raw/")))

    @contextmanager
    def _locked(self):
        """Nova and the window's server may both write. The file is locked once, however deep the calls go."""
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.dir / ".lock", "a") as fh:
                if not self._depth:
                    fcntl.flock(fh, fcntl.LOCK_EX)
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1

    def _base(self, rel: str) -> Path:
        return self.dir / WRITTEN / rel

    # ---- writing
    def save(self, rel: str, text: str, what: str, day: str = "") -> str:
        """Writes a page, with what a person changed in it since Nova wrote it last, and its line in the index and the log.
        what: the page in a few words. Returns the text as it stands in the file."""
        path, base = self.path(rel), self._base(rel)
        with self._locked():
            text = "\n".join(ln for ln in text.strip().splitlines() if not threat_reason(ln)) + "\n"
            mine, own = self.read(rel), set()
            before = base.read_text(encoding="utf-8") if base.exists() else ""
            full = text
            if mine:
                full, own = merge(before, mine, text)
            atomic.write_text(path, full)
            atomic.write_text(base, "\n".join(ln for ln in full.splitlines() if ln not in own) + "\n")
            day = day or date.today().isoformat()
            title = next((ln[2:].strip() for ln in full.splitlines() if ln.startswith("# ")), path.stem)
            what = "" if threat_reason(what) else " ".join(what.split())
            self._index(rel, f"- [{_plain(title)}]({rel}): {what} ({day})")
            self._log(f"{'Changed' if mine else 'Added'} [{_plain(title)}]({rel})")
        return full

    def save_raw(self, name: str, text: str) -> str:
        """A source, word for word; not in the index."""
        rel = f"raw/{name}.md"
        with self._locked():
            atomic.write_text(self.path(rel), text)
        return rel

    def remove_raw(self, name: str) -> None:
        self.path(f"raw/{name}.md").unlink(missing_ok=True)

    def _index(self, rel: str, line: str | None) -> None:
        """Puts, replaces or (None) removes the line of one page. Other lines stay as they are."""
        lines = [ln for ln in (self.read(INDEX) or "# Index\n").splitlines()]
        at = next((i for i, ln in enumerate(lines) if f"]({rel})" in ln), None)
        if at is not None:
            lines[at:at + 1] = [line] if line else []
        elif line:
            head = f"## {rel.split('/')[0]}"
            if head not in lines:
                lines += ["", head]
            lines.insert(lines.index(head) + 1, line)
        atomic.write_text(self.dir / INDEX, "\n".join(lines).strip() + "\n")

    def _log(self, what: str) -> None:
        with open(self.dir / LOG, "a", encoding="utf-8") as fh:
            fh.write(f"- {date.today().isoformat()} {what}\n")

    # ---- forgetting
    def remove(self, rel: str) -> None:
        """A page goes, with its line in the index and the log, and every fact elsewhere that points only to it."""
        with self._locked():
            for p in (self.path(rel), self._base(rel)):
                p.unlink(missing_ok=True)
            self._index(rel, None)
            log = self.dir / LOG
            if log.exists():
                atomic.write_text(log, "".join(ln for ln in log.read_text(encoding="utf-8").splitlines(True) if f"]({rel})" not in ln))
            self._log("Removed a page")
            for other in self.pages():
                left = [self._without(p, other, rel) for p in (self.path(other), self._base(other)) if p.exists()]
                if left and not any(left[0]) and other.split("/")[0] != rel.split("/")[0]:
                    self.remove(other)

    name = "wiki"

    def scrub(self, req):
        """Forgetting (words.WordsStore): a page named for what went goes; elsewhere, the lines that hold it go
        (pages, sources, the index and the log)."""
        return ScrubReport(self.name, self._forget(req.matches) if self.dir.exists() else 0)

    def holds(self, matches) -> int:
        if not self.dir.exists():
            return 0
        return sum(1 for p in self._files() for ln in p.read_text(encoding="utf-8").splitlines() if matches(ln))

    def _files(self) -> list[Path]:
        return [p for p in [*self.dir.glob("*/*.md"), *self.dir.glob(f"{WRITTEN}/*/*.md"), self.dir / INDEX,
                            self.dir / LOG] if p.is_file()]

    def _forget(self, touches) -> int:
        n = 0
        with self._locked():
            for rel in self.pages():
                text = self.read(rel)
                title = next((ln[2:] for ln in text.splitlines() if ln.startswith("# ")), "")
                if touches(f"{PurePosixPath(rel).stem.replace('-', ' ')} {title}"):
                    self.remove(rel)
                    n += 1
            for p in self._files():
                lines = p.read_text(encoding="utf-8").splitlines()
                kept = [ln for ln in lines if not touches(ln)]
                if len(kept) != len(lines):
                    n += len(lines) - len(kept)
                    atomic.write_text(p, "\n".join(kept).strip() + "\n")
        return n

    def _without(self, path: Path, page: str, gone: str) -> list[str]:
        """Takes the facts of `gone` out of one file; returns the lines with something in them that are not headings."""
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            to = self.targets(page, line)
            if gone in to:
                if set(to) == {gone}:
                    continue
                line = _LINK.sub(lambda m: "" if self.targets(page, m[0]) == [gone] else m[0], line)
                line = re.sub(r"\(\s*(?:,\s*)+", "(", re.sub(r"(?:,\s*)+(?=[,)])", "", line))      # the commas beside it
            out.append(line)
        atomic.write_text(path, "\n".join(out).strip() + "\n")
        return [ln for ln in out if ln.strip() and not ln.startswith("#")]

    def targets(self, page: str, line: str) -> list[str]:
        """The pages that the links of one line lead to, as paths from the top."""
        out = []
        for _, to in _LINK.findall(line):
            if "://" not in to:
                full = os.path.normpath(os.path.join(os.path.dirname(page), to.split("#")[0]))
                out.append(PurePosixPath(full).as_posix())
        return out

    def proven(self, page: str, text: str, keep: str = "") -> str:
        """Only headings, lines that stand in `keep`, and facts that point to a page that exists."""
        kept = set(keep.splitlines())
        return "\n".join(ln for ln in text.splitlines() if not ln.strip() or ln.startswith("#") or ln in kept or
                         any(self.path(t).exists() for t in self.targets(page, ln) if t.endswith(".md") and not t.startswith(".")))

    # ---- for the model
    def pointer(self) -> str:
        """The one line about the pages that is always loaded; "" while there are none."""
        if not (self.dir / INDEX).exists():
            return ""
        return ("## Your pages\nYou also keep linked pages about meetings, people and projects: what was said, agreed and is still "
                f"open. Read them with memory_page, the index first. The files are in {self.dir} and other tools may read them.")

    def show(self, rel: str) -> str:
        """A page for the model, as data; a line that looks like an order is hidden, also when it came in by hand."""
        rel = (rel or INDEX).strip().removeprefix("./")
        if Path(rel).is_relative_to(self.dir):
            rel = self.rel(rel)
        text = self.read(rel)
        if not text:
            return f"There is no page {rel}. Read {INDEX} to see what there is."
        safe = "\n".join("[hidden: this line looks like an order]" if threat_reason(ln) else ln for ln in text.splitlines())
        return f"File: {self.path(rel)}\n" + redact.fence(f"PAGE {rel}", safe, MAX_READ)


def _plain(title: str) -> str:
    return re.sub(r"[\[\]()]", "", title)


PAGE_TOOL = {
    "name": "memory_page",
    "description": (
        "Read one of your own linked pages: meetings, the people in them and the projects they were about. Use it for what was "
        "said or agreed in a meeting or with a person, and what is still open. Start with index.md, then open the pages that "
        "fit; links on a page lead to others. raw/ pages are transcripts. The first line of the answer is the file itself: give "
        "that path to another tool or agent that has to work with it, for example to make a PDF."),
    "strict": True,
    "input_schema": {"type": "object", "properties": {
        "path": {"type": "string", "description": "for example index.md or people/maya.md"}},
        "required": ["path"], "additionalProperties": False},
}


def run_tool(wiki: Wiki, inp: dict) -> str:
    try:
        return wiki.show(str(inp.get("path") or ""))
    except ValueError as e:
        return str(e)
