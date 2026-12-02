"""Append-only event log shared by a team.

Every person appends only to their own file (``events/<person>.jsonl``) inside
the team folder, so a file-sync tool (a shared drive, a synced cloud folder)
never sees two writers on the same file. The team state is the ordered merge
of every file. Order is a Lamport clock, so it does not depend on machine
clocks being in sync.
"""
from __future__ import annotations

import json
import contextlib
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterable

_SAFE = re.compile(r"[^a-z0-9_.-]+")


def slug(name: str) -> str:
    return _SAFE.sub("-", name.strip().lower()).strip("-") or "anon"


def order_key(ev: dict) -> tuple:
    return (ev.get("lc", 0), ev.get("slug", ""), ev.get("seq", 0))


class EventLog:
    def __init__(self, folder: str | os.PathLike, author: str):
        self.folder = Path(folder)
        self.dir = self.folder / "events"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.author = author
        self.slug = slug(author)
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[tuple[int, int], list[dict]]] = {}

    # -- reading -----------------------------------------------------------
    def _read_file(self, path: Path) -> list[dict]:
        try:
            st = path.stat()
        except OSError:
            return []
        stamp = (st.st_size, st.st_mtime_ns)
        hit = self._cache.get(path.name)
        if hit and hit[0] == stamp:
            return hit[1]
        out: list[dict] = []
        try:
            raw = path.read_bytes()
        except OSError:
            return hit[1] if hit else []
        for line in raw.split(b"\n"):
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue  # a half-synced last line: picked up on the next read
            if isinstance(ev, dict) and "type" in ev:
                out.append(ev)
        self._cache[path.name] = (stamp, out)
        return out

    def authors(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.jsonl"))

    def by_author(self, author_slug: str) -> list[dict]:
        return self._read_file(self.dir / f"{author_slug}.jsonl")

    def all(self) -> list[dict]:
        events: list[dict] = []
        for p in self.dir.glob("*.jsonl"):
            events.extend(self._read_file(p))
        events.sort(key=order_key)
        return events

    def stamp(self) -> str:
        """Cheap change marker for the whole folder."""
        parts = []
        for p in sorted(self.dir.glob("*.jsonl")):
            try:
                st = p.stat()
                parts.append(f"{p.stem}:{st.st_size}")
            except OSError:
                pass
        return "|".join(parts)

    # -- writing -----------------------------------------------------------
    @contextlib.contextmanager
    def exclusive(self, name: str):
        """Serialize a journal operation across processes sharing this directory."""
        from .recovery import Busy, CardLock
        deadline = time.monotonic() + 15
        while True:
            try:
                lock = CardLock(self.folder, name)
                break
            except Busy:
                if time.monotonic() >= deadline:
                    raise Busy("Otra operación sigue escribiendo en el diario del equipo. Vuelve a intentarlo.")
                time.sleep(.025)
        try:
            yield
        finally:
            lock.close()

    def append(self, ficha: str | None, type_: str, data: dict | None = None,
               base_rev: int | None = None, ts: float | None = None) -> dict:
        with self._lock, self.exclusive("journal:" + self.slug):
            everything = self.all()
            own = self.by_author(self.slug)
            seq = (own[-1]["seq"] + 1) if own else 1
            if ficha is None:
                if type_ != "card.opened":
                    raise ValueError("Sólo el alta puede reservar un identificador de ficha.")
                ficha = f"{self.slug}-{seq}"
            lc = (max((e.get("lc", 0) for e in everything), default=0)) + 1
            ev: dict[str, Any] = {
                "id": f"{self.slug}:{seq}", "seq": seq, "lc": lc,
                "ts": ts if ts is not None else time.time(),
                "author": self.author, "slug": self.slug,
                "ficha": ficha, "type": type_, "data": data or {},
            }
            if base_rev is not None:
                ev["base_rev"] = base_rev
            self._write(self.dir / f"{self.slug}.jsonl", [ev])
            return ev

    def ingest(self, author_slug: str, events: Iterable[dict]) -> int:
        """Store events of another person received from a peer. Returns how many were new."""
        author_slug = slug(author_slug)
        if author_slug == self.slug:
            return 0
        from .rules import EVENT, MERGE_POLICY_LOCK
        events = list(events)
        changes_freeze = any(e.get("type") == EVENT and isinstance(e.get("data"), dict)
                             and isinstance(e["data"].get("changes"), dict) and "merge_freeze" in e["data"]["changes"] for e in events)
        policy_lock = self.exclusive(MERGE_POLICY_LOCK) if changes_freeze else contextlib.nullcontext()
        with policy_lock, self._lock, self.exclusive("journal:" + author_slug):
            have = self.by_author(author_slug)
            last = have[-1]["seq"] if have else 0
            fresh = sorted((e for e in events if e.get("slug") == author_slug and e.get("seq", 0) > last),
                           key=lambda e: e["seq"])
            # only a gapless continuation is accepted, so a file never has holes
            keep = []
            for e in fresh:
                if e["seq"] == last + 1:
                    keep.append(e)
                    last += 1
            if keep:
                self._write(self.dir / f"{author_slug}.jsonl", keep)
            return len(keep)

    def _write(self, path: Path, events: list[dict]) -> None:
        with open(path, "a+b") as f:
            # A process can die midway through its last line. Keep those bytes for inspection
            # and start the next event on a fresh line so replay can recover its sequence.
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            for ev in events:
                f.write((json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        self._cache.pop(path.name, None)
