"""Rolling snapshots of nova.db: one a day for the last 7 days and one a month for the last 12 months.

A snapshot is a whole copy of the database made by SQLite's backup (consistent while Nova runs), kept only for the
person (mode 600) in snapshots/ beside nova.db. It is a store of the person's words like any other (words.WordsStore):
a forget reaches every snapshot, so a backup never brings back what they asked to let go.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Callable

from novakit.brain.memory.words import WIPED, ScrubReport, ScrubRequest, scrub_text

DAILY, MONTHLY = 7, 12
_FTS_PARTS = ("_data", "_idx", "_content", "_docsize", "_config")
# the rows a forget names by id in this package's own tables (the rest is found by its words)
_BY_ID = {"memory_ids": (("DELETE FROM memories WHERE id IN ({q})", "DELETE FROM memories_fts WHERE rowid IN ({q})",
                          "DELETE FROM memory_entities WHERE memory_id IN ({q})",
                          "DELETE FROM memory_log WHERE memory_id IN ({q})")),
          "message_ids": (f"UPDATE messages SET text = '{WIPED}' WHERE id IN ({{q}})",),
          "session_ids": ("UPDATE sessions SET summary = '', title = '' WHERE id IN ({q})",)}


class Snapshots:
    name = "snapshots"

    def __init__(self, db: Path, folder: Path, writer=None):
        self.db, self.folder, self.writer = Path(db), Path(folder), writer

    def files(self) -> list[Path]:
        """Each snapshot once (a month's first one is the same file as that day's)."""
        out, seen = [], set()
        for p in sorted(self.folder.glob("*.db")) if self.folder.is_dir() else []:
            if p.stat().st_ino not in seen:
                seen.add(p.stat().st_ino)
                out.append(p)
        return out

    def make(self, day: str) -> Path | None:
        """Today's snapshot (once a day), the month's first one kept as the month's, older ones let go."""
        daily = self.folder / f"daily-{day}.db"
        if daily.exists() or not self.db.exists():
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)
        tmp = daily.with_suffix(".part")
        tmp.unlink(missing_ok=True)
        if self.writer is not None:
            with self.writer.turn():            # no write lands half in, half out
                self._copy(tmp)
        else:
            self._copy(tmp)
        os.replace(tmp, daily)
        monthly = self.folder / f"monthly-{day[:7]}.db"
        if not monthly.exists():
            os.link(daily, monthly)             # the same file twice until one of them goes
        for prefix, keep in (("daily-", DAILY), ("monthly-", MONTHLY)):
            for old in sorted(self.folder.glob(f"{prefix}*.db"))[:-keep]:
                old.unlink(missing_ok=True)
        return daily

    def _copy(self, dst: Path) -> None:
        fd = os.open(dst, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(str(self.db))) as src, closing(sqlite3.connect(str(dst))) as out:
            src.backup(out)
            out.execute("PRAGMA journal_mode = DELETE")      # a snapshot is one file, never a WAL beside it

    # ---- words.WordsStore
    def holds(self, matches: Callable[[str], bool]) -> int:
        return sum(1 for p in self.files() if any(True for _ in self._cells(p, matches)))

    def scrub(self, req: ScrubRequest) -> ScrubReport:
        return ScrubReport(self.name, sum(self._scrub_one(p, req) for p in self.files()))

    @staticmethod
    def _tables(con) -> dict[str, list[str]]:
        rows = con.execute("SELECT name, COALESCE(sql, '') FROM sqlite_master WHERE type = 'table'").fetchall()
        names = [n for n, _sql in rows]
        fts = {n for n in names if any(n.endswith(s) for s in _FTS_PARTS) and n.rsplit("_", 1)[0] in names}
        # an index over another table's text (content=...) follows that table through its triggers
        fts |= {n for n, sql in rows if sql.upper().startswith("CREATE VIRTUAL TABLE") and "content=" in sql.lower()}
        out = {}
        for t in names:
            if t in fts or t.startswith("sqlite_"):
                continue
            cols = [r[1] for r in con.execute(f"PRAGMA table_xinfo('{t}')")
                    if "INT" not in (r[2] or "").upper() and "REAL" not in (r[2] or "").upper()]
            if cols:
                out[t] = cols
        return out

    def _cells(self, path: Path, matches):
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as con:
            for t, cols in self._tables(con).items():
                try:
                    rows = con.execute(f"SELECT rowid, {', '.join(cols)} FROM \"{t}\"").fetchall()
                except sqlite3.OperationalError:
                    continue
                for r in rows:
                    for c, v in zip(cols, r[1:]):
                        if isinstance(v, str) and v and matches(v):
                            yield t, r[0], c, v

    def _scrub_one(self, path: Path, req: ScrubRequest) -> int:
        cells = list(self._cells(path, req.matches))
        ids = {k: list(getattr(req, k, None) or ()) for k in _BY_ID}
        if not cells and not any(ids.values()):
            return 0
        with closing(sqlite3.connect(str(path))) as con:
            con.execute("PRAGMA secure_delete = ON")
            for k, sqls in _BY_ID.items():
                if ids[k]:
                    for sql in sqls:
                        try:
                            con.execute(sql.format(q=",".join("?" * len(ids[k]))), ids[k])
                        except sqlite3.OperationalError:
                            pass
            for t, rowid, c, v in cells:
                con.execute(f"UPDATE \"{t}\" SET \"{c}\" = ? WHERE rowid = ?", (scrub_text(v, req.matches)[0], rowid))
            for t, sql in con.execute("SELECT name, sql FROM sqlite_master WHERE sql LIKE 'CREATE VIRTUAL TABLE%fts5%'"
                                      ).fetchall():
                # an index over another table is made again from it; one with its own text drops old pages
                cmd = "rebuild" if "content=" in sql.lower() and "content=''" not in sql.lower() else "optimize"
                try:
                    con.execute(f"INSERT INTO \"{t}\"(\"{t}\") VALUES ('{cmd}')")
                except sqlite3.OperationalError:
                    pass
            con.commit()
            con.execute("VACUUM")
        return len(cells)
