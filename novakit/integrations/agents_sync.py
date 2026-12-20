"""The sync between Nova's memory and the user's other agents (Hermes, OpenClaw): the ledger of what was imported and
written, what may be shared, the daily backup, the import of notes and skills, the export, and watching for changes.

- Writing into their files is opt-in only: agents.share "both" (default "import", read-only) and that agent on
  keep_updated. Then Nova writes durable facts about the user, their people and projects, and the right spelling of
  names it once misheard, in each agent's own format, tagged "[Nova] ...". Screen content, typed text
  and keys never leave Nova (agents.never_share). Before the first write of each day, the files it
  may write are copied to Nova/backups/agents/<agent>-<time>/. No backup, no write.

Conflicts (two-way mode): the newest wins in Nova. Nova never deletes or edits another agent's own entry: it
changes only entries it wrote ("[Nova] ..."). When Nova's newer fact replaces one that came from an agent,
Nova adds the new fact to that agent marked as newer (Hermes: a new entry "... (newer than: ...)"; OpenClaw:
its section plus an "Update" line in today's daily note, its own convention for new information).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from novakit.brain.memory import memory as memory_mod
from novakit.brain.memory import skills as skills_mod
from novakit.core.store import now_iso
from novakit.settings import agents as agents_settings
from novakit.integrations import agents_files
from novakit.integrations.agents_files import LABELS, TAGS, Agent, key, strip_tag, tag_of

MAX_ENTRY = 600                  # Nova's memory.MAX_ENTRY_CHARS
CORRECTIONS_KEY = "__corrections__"


def classify(store: str, text: str, mode: str = "classify", sort=None) -> str | None:
    """Nova memory section for a note: user (who they are), people, projects, or None (that agent's own notes). sort: the model
    on this Mac (novakit/brain/decide/notes.py)."""
    if store == "user":
        return "user"
    if mode == "off":
        return None
    return (sort(text) if sort else None) or ("projects" if mode == "all" else None)


class SyncMixin:
    """Bridge: the ledger, importing, exporting and watching."""

    # ---- state ------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            s = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        s.setdefault("imported", {})
        s.setdefault("exported", {})
        s.setdefault("skills", {})
        s.setdefault("backups", {})
        s.setdefault("history_offset", None)
        s.setdefault("agents", {})
        return s

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        agents_files.atomic_write(self.state_path, json.dumps(self.state, indent=1, ensure_ascii=False), 0o600)


    # ---- privacy -------------------------------------------------------------------------------------------
    def shareable(self, text: str, cfg: dict) -> bool:
        words = cfg.get("never_share")
        if words is None:
            words = agents_settings.NEVER_SHARE
        low = (text or "").lower()
        for w in words:
            if re.search(r"(?<![a-z0-9])" + re.escape(str(w).lower()) + r"(?![a-z0-9])", low):
                return False
        try:
            if memory_mod.scan_text(text):
                return False
        except Exception:
            pass
        return True

    def _may_write(self, agent: Agent) -> bool:
        """Never write a real agent's files from a test run: under pytest only folders outside the home count."""
        if os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                agent.root.resolve().relative_to(agents_files.REAL_HOME.resolve())
                return False
            except (ValueError, OSError):
                return True
        return True

    def backup(self, agent: Agent) -> str | None:
        """Copies the files Nova may write, once a day before the first write. None means: do not write."""
        day = datetime.now().strftime("%Y-%m-%d")
        rec = self.state["backups"].get(agent.name) or {}
        if rec.get("day") == day and rec.get("path") and Path(rec["path"]).exists():
            return rec["path"]
        dest = self.data / "backups" / "agents" / f"{agent.name}-{datetime.now():%Y%m%d-%H%M%S}"
        try:
            dest.mkdir(parents=True, exist_ok=False)
            os.chmod(dest, 0o700)
            manifest = {"agent": agent.name, "root": str(agent.root), "at": now_iso(), "files": {}}
            for store, p in agent.files().items():
                if p.exists():
                    shutil.copy2(p, dest / f"{store}-{p.name}")
                    manifest["files"][f"{store}-{p.name}"] = str(p)
            (dest / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        except OSError as e:
            self.log(f"  (agents: backup of {agent.label} failed: {type(e).__name__}; nothing written)")
            return None
        self.state["backups"][agent.name] = {"day": day, "path": str(dest), "first": (rec.get("first") or str(dest))}
        self._prune_backups(agent.name)
        return str(dest)

    def _prune_backups(self, name: str, keep: int = 14) -> None:
        d = self.data / "backups" / "agents"
        olds = sorted(p for p in d.glob(f"{name}-*") if p.is_dir())
        first = (self.state["backups"].get(name) or {}).get("first")
        for p in olds[:-keep]:
            if str(p) != first:                       # the very first backup is kept for good
                shutil.rmtree(p, ignore_errors=True)

    def _write(self, agent: Agent, store: str, ops: list[tuple]) -> list[str]:
        if not ops:
            return []
        if not self._may_write(agent):
            return ["test"] * len(ops)
        if not self.backup(agent):
            return ["no backup"] * len(ops)
        try:
            return agent.apply(store, ops)
        except Exception as e:
            self.log(f"  (agents: writing {agent.label} failed: {type(e).__name__})")
            return ["error"] * len(ops)

    # ---- one sync ------------------------------------------------------------------------------------------
    @contextmanager
    def _state_locked(self):
        """The ledger is shared by Nova and the Nova window: one writer at a time, always the newest copy."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / ".state.lock", "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                self.state = self._load()
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def sync(self, reason: str = "manual", force_detect: bool = False, only: str | None = None,
             consent: bool = False) -> dict:
        """Imports from the agents the user said yes to (mode keep_updated), or from `only` when they just asked
        (consent). Writes into their files only when agents.share is both and that agent is keep_updated."""
        with self._lock, self._state_locked():
            cfg = self.cfg()
            res = {"at": now_iso(), "reason": reason, "imported": 0, "exported": 0, "skills": 0, "skipped": [],
                   "error": "", "agents": [], "by_section": {}}
            share = str(cfg.get("share") or "import")
            agents = self.detect(force_detect)
            if only:
                agents = {only: agents[only]} if only in agents else {}
            agents = {n: a for n, a in agents.items()
                      if (consent and self.mode(n, cfg) != "separate") or self.mode(n, cfg) == "keep_updated"}
            res["agents"] = sorted(agents)
            if share == "off" or not agents:
                self.last = res
                self._save_quietly()
                return res
            kinds = list(cfg.get("share_kinds") or ["user", "people", "projects", "corrections"])
            try:
                if not only:
                    self._nova_changes(agents, cfg, res, write=share == "both")
                for n, a in agents.items():
                    follow = self.mode(n, cfg) == "keep_updated"
                    self._import(a, cfg, kinds, res, follow_removals=follow)
                    if share == "both" and follow:
                        self._export(a, cfg, kinds, res)
                    if str(cfg.get("import_skills") or "own") != "off":
                        self._import_skills(a, cfg, res)
                    self.state["agents"].setdefault(n, {})["last_import"] = now_iso()
            except Exception as e:
                res["error"] = f"{type(e).__name__}: {e}"
                self.log(f"  (agents: sync error {type(e).__name__})")
            self.last = res
            self._save_quietly()
            self._sig = self._signature()
            return res

    def _save_quietly(self):
        try:
            self._save()
        except OSError:
            pass

    def _nova_entries(self) -> dict[str, list[str]]:
        return {s: self.memory.entries(s) for s in memory_mod.SECTIONS}

    def _nova_keys(self) -> set[str]:
        return {key(e) for es in self._nova_entries().values() for e in es}

    # import ----------------------------------------------------------------------------------------------
    def _import(self, a: Agent, cfg: dict, kinds: list[str], res: dict, follow_removals: bool = True) -> None:
        imported = self.state["imported"]
        mode = str(cfg.get("import_notes") or "classify")
        nova_keys = self._nova_keys()
        exported = self.state["exported"].setdefault(a.name, {})
        for store in a.stores:
            entries = a.read(store)
            if entries is None:
                res["skipped"].append(f"{a.label} {store} file could not be read")
                continue
            seen = set()
            for e in entries:
                origin = tag_of(e)
                if origin and origin != a.name:
                    continue                      # Nova's own, or relayed by Nova from another agent
                body = strip_tag(e)
                k = key(body)
                if not k:
                    continue
                seen.add(k)
                if k in imported or k in exported:
                    continue
                if k in nova_keys:
                    imported[k] = {"agent": a.name, "store": store, "state": "present", "ts": now_iso()}
                    continue
                section = classify(store, body, mode, self.sort)
                if section is None or section not in kinds:
                    continue
                entry = f"{TAGS[a.name]} {body}"
                if len(entry) > MAX_ENTRY:
                    res["skipped"].append(f"a {a.label} note is too long for Nova's memory")
                    continue
                out = self.memory.add(section, entry, source=a.name)
                if out.startswith("Saved"):
                    imported[k] = {"agent": a.name, "store": store, "section": section, "nova_entry": entry,
                                   "state": "active", "ts": now_iso()}
                    nova_keys.add(k)
                    res["imported"] += 1
                    res.setdefault("by_section", {})[section] = res.setdefault("by_section", {}).get(section, 0) + 1
                elif out.startswith("Already"):
                    imported[k] = {"agent": a.name, "store": store, "state": "present", "ts": now_iso()}
                else:
                    res["skipped"].append(f"{a.label}: {out.split('.')[0]}")
            # the agent dropped a note Nova copied: drop Nova's unchanged copy (that agent owns the note)
            if not entries or not follow_removals:
                continue                          # an emptied file looks like a reset: keep everything
            for k, rec in list(imported.items()):
                if rec.get("agent") != a.name or rec.get("store") != store or rec.get("state") != "active":
                    continue
                if k in seen:
                    continue
                nova_entry, section = rec.get("nova_entry") or "", rec.get("section") or ""
                if section and nova_entry in self.memory.entries(section):
                    self.memory.remove(section, nova_entry, source=a.name)
                rec["state"], rec["ts"] = "gone", now_iso()

    # export ------------------------------------------------------------------------------------------------
    def _store_for(self, section: str) -> str:
        return "user" if section in ("user", CORRECTIONS_KEY) else "notes"

    def _export(self, a: Agent, cfg: dict, kinds: list[str], res: dict) -> None:
        exported = self.state["exported"].setdefault(a.name, {})
        theirs: set[str] = set()
        for store in a.stores:
            for e in a.read(store) or []:
                theirs.add(key(e))
        ops: dict[str, list[tuple]] = {"user": [], "notes": []}
        pending: dict[str, list[tuple[str, dict]]] = {"user": [], "notes": []}
        for section, entries in self._nova_entries().items():
            if section not in kinds:
                continue
            for e in entries:
                origin = tag_of(e)
                if origin == a.name:
                    continue
                k = key(e)
                if not k or k in exported:
                    continue                      # written once already; if they removed it, that stands
                if k in theirs:
                    exported[k] = {"section": section, "written": None, "state": "theirs", "ts": now_iso()}
                    continue
                if not self.shareable(e, cfg):
                    continue
                text = e.strip() if origin in TAGS and origin != "nova" else f"{TAGS['nova']} {strip_tag(e)}"
                store = self._store_for(section)
                ops[store].append(("add", text))
                pending[store].append((k, {"section": section, "written": text, "state": "active", "ts": now_iso()}))
        if "corrections" in kinds:
            self._corrections_op(a, cfg, ops, pending, exported)
        for store in ("user", "notes"):
            if not ops[store]:
                continue
            for (k, rec), st in zip(pending[store], self._write(a, store, ops[store])):
                if st in ("ok", "present"):
                    exported[k] = rec
                    res["exported"] += 1
                elif st == "full":
                    res["skipped"].append(f"{a.label} {'user profile' if store == 'user' else 'notes'} is full")
                elif st not in ("test",):
                    res["skipped"].append(f"{a.label}: {st}")

    def _corrections_text(self) -> str:
        try:
            fixes = json.loads(self.hearing_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        meant = []
        for v in (fixes.values() if isinstance(fixes, dict) else []):
            v = " ".join(str(v).split())
            if v and v not in meant:
                meant.append(v)
        if not meant:
            return ""
        head = "[Nova] Right spellings of names the user says (speech-to-text often mishears them): "
        while meant and len(head + ", ".join(meant) + ".") > 400:
            meant.pop(0)                                       # the oldest go first
        return head + ", ".join(meant) + "." if meant else ""

    def _corrections_op(self, a, cfg, ops, pending, exported):
        text = self._corrections_text()
        prev = (exported.get(CORRECTIONS_KEY) or {}).get("written")
        if not text or text == prev or not self.shareable(text, {"never_share": []}):
            return
        rec = {"section": CORRECTIONS_KEY, "written": text, "state": "active", "ts": now_iso()}
        ops["user"].append(("replace", prev, text) if prev else ("add", text))
        pending["user"].append((CORRECTIONS_KEY, rec))

    # Nova's own replace / remove since the last sync ---------------------------------------------------------
    def _nova_changes(self, agents: dict[str, Agent], cfg: dict, res: dict, write: bool = True) -> None:
        hist = Path(self.memory.dir) / "history.jsonl"
        size = hist.stat().st_size if hist.exists() else 0
        off = self.state.get("history_offset")
        if off is None or off > size:
            self.state["history_offset"] = size          # first run: today's memory is shared by _export
            return
        if off == size:
            return
        with open(hist, "rb") as fh:
            fh.seek(off)
            chunk = fh.read(size - off)
        cut = chunk.rfind(b"\n") + 1
        self.state["history_offset"] = off + cut
        for line in chunk[:cut].decode("utf-8", "replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("source") in TAGS and rec.get("source") != "nova" or rec.get("action") not in ("replace", "remove"):
                continue
            old, new = rec.get("old") or "", rec.get("new") or ""
            k_old = key(old)
            imp = self.state["imported"].get(k_old)
            if imp and imp.get("state") == "active":
                imp["state"] = "superseded" if rec["action"] == "replace" else "dismissed"
                imp["ts"] = now_iso()
            if not write:
                continue
            for a in agents.values():
                exported = self.state["exported"].setdefault(a.name, {})
                ex = exported.get(k_old)
                store = self._store_for(rec.get("section") or "")
                if ex and ex.get("written"):
                    if rec["action"] == "remove" or not self.shareable(new, cfg):
                        st = self._write(a, store, [("remove", ex["written"])])
                        ex["state"] = "removed"
                    else:
                        text = f"{TAGS['nova']} {strip_tag(new)}"
                        st = self._write(a, store, [("replace", ex["written"], text)])
                        if st and st[0] in ("ok", "present"):
                            exported[key(new)] = {"section": rec.get("section"), "written": text, "state": "active",
                                                  "ts": now_iso()}
                            ex["state"] = "replaced"
                            res["exported"] += 1
                    continue
                if (imp and imp.get("agent") == a.name and rec["action"] == "replace"
                        and (rec.get("section") or "") in (cfg.get("share_kinds") or [])
                        and self.shareable(new, cfg) and key(new) not in exported):
                    text = f"{TAGS['nova']} {strip_tag(new)}"
                    if self._may_write(a) and self.backup(a):
                        ops = a.supersede(store, old, text)
                        st = self._write(a, store, ops)
                        if st and st[0] in ("ok", "present"):
                            exported[key(new)] = {"section": rec.get("section"), "written": ops[0][1],
                                                  "state": "active", "supersedes": k_old, "ts": now_iso()}
                            res["exported"] += 1

    # skills ---------------------------------------------------------------------------------------------------
    def _import_skills(self, a: Agent, cfg: dict, res: dict) -> None:
        mode = str(cfg.get("import_skills") or "own")
        ledger = self.state["skills"]
        for name, path, own in a.skill_files():
            if mode == "own" and not own:
                continue
            n = skills_mod.normalize_name(name)
            lk = f"{a.name}:{n}"
            rec = ledger.get(lk)
            try:
                text = agents_files.read_text(path, a.root)
            except (OSError, UnicodeDecodeError):
                continue
            h = agents_files.text_hash(text)
            if rec and rec.get("src_hash") == h:
                continue
            fm, body = skills_mod.split_front_matter(text)
            desc = " ".join(str(fm.get("description") or "").split())[:290]
            if not desc or not body.strip():
                continue
            exists = self.skills.exists(n)
            if exists and not rec:
                ledger[lk] = {"state": "nova has its own", "src_hash": h, "ts": now_iso()}
                continue
            if rec and not exists and rec.get("nova_hash"):
                rec.update({"state": "deleted in Nova", "src_hash": h})
                continue                                   # the user deleted it in Nova: it stays deleted
            if exists and rec:
                cur = self.skills.read(n) or ""
                nova_file = Path(self.skills.dir) / n / "SKILL.md"
                if agents_files.text_hash(cur) != rec.get("nova_hash") and nova_file.stat().st_mtime > path.stat().st_mtime:
                    rec.update({"src_hash": h, "state": "Nova's copy is newer"})
                    continue
            rel = path.relative_to(a.root) if path.is_relative_to(a.root) else path.name
            footer = (f"\n\n---\nImported from {a.label} ({rel}). Steps that name {a.label}'s own tools may need "
                      f"Nova's tools instead.")
            out = self.skills.save(n, desc, body.strip() + footer, source=a.name)
            if out.startswith(("Saved", "Updated")):
                ledger[lk] = {"state": "imported", "src_hash": h, "nova_hash": agents_files.text_hash(self.skills.read(n) or ""),
                              "path": str(path), "ts": now_iso()}
                res["skills"] += 1
            else:
                ledger[lk] = {"state": "refused", "why": out[:120], "src_hash": h, "ts": now_iso()}

    # ---- watching ------------------------------------------------------------------------------------------
    def _signature(self):
        sig = []
        paths = [self.hearing_path] + sorted(Path(self.memory.dir).glob("*.md")) + [Path(self.memory.dir) / "history.jsonl"]
        for a in self._agents.values():
            paths += a.watch_paths()
        for p in paths:
            try:
                st = p.stat()
                sig.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((str(p), 0, 0))
        return tuple(sig)

    def changed(self) -> bool:
        return self._signature() != self._sig

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="agents-bridge", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        try:
            r = self.sync("start", force_detect=True)
            found = sorted(self._agents)
            if found:
                self.log(f"  (agents: {', '.join(LABELS[n] for n in found)} found; "
                         + ", ".join(f"{LABELS[n]} {self.mode(n)}" for n in found)
                         + (f"; imported {r['imported']}, skills {r['skills']}, shared {r['exported']})" if r.get("agents") else ")"))
        except Exception as e:
            self.log(f"  (agents: start sync failed: {type(e).__name__})")
        day = datetime.now().date()
        while not self._stop.is_set():
            wait = max(10, int(self.cfg().get("poll_seconds") or 60))
            self._wake.wait(wait)
            poked = self._wake.is_set()
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                new_day = datetime.now().date() != day
                if new_day:
                    day = datetime.now().date()
                    self.detect(force=True)
                if poked or new_day or self.changed():
                    self.sync("change" if not new_day else "daily")
            except Exception as e:
                self.log(f"  (agents: sync failed: {type(e).__name__})")
