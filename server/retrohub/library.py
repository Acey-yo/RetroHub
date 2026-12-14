"""ROM-Bibliothek: Ordner scannen, Metadaten (ES-DE gamelist.xml), SQLite."""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from . import arcade
from .systems import BY_FOLDER, BY_ID, SYSTEMS, System

log = logging.getLogger("retrohub.library")

SKIP_DIRS = {"media", "images", "videos", "manuals", "downloaded_media", "covers", "screenshots",
             "marquees", "snaps", "boxart", "bios", "saves", "states"}
REGION_TAGS = {
    "usa": "USA", "us": "USA", "europe": "EU", "eu": "EU", "germany": "DE", "de": "DE",
    "japan": "JP", "jp": "JP", "world": "World", "france": "FR", "spain": "ES", "italy": "IT",
    "uk": "UK", "australia": "AU", "korea": "KR",
    # Kürzel aus Scene-Sets: (E), (U), (J), (G)
    "e": "EU", "u": "USA", "j": "JP", "g": "DE", "ger": "DE",
}
_TAG_RE = re.compile(r"\s*[\(\[]([^\)\]]*)[\)\]]")

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    system TEXT NOT NULL,
    path TEXT NOT NULL,
    rel TEXT NOT NULL,
    stem TEXT NOT NULL,
    title TEXT NOT NULL,
    sort TEXT NOT NULL,
    tags TEXT DEFAULT '',
    region TEXT DEFAULT '',
    size INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0,
    description TEXT DEFAULT '',
    year TEXT DEFAULT '',
    genre TEXT DEFAULT '',
    players TEXT DEFAULT '',
    developer TEXT DEFAULT '',
    favorite INTEGER DEFAULT 0,
    play_count INTEGER DEFAULT 0,
    last_played REAL,
    playtime INTEGER DEFAULT 0,
    cover TEXT DEFAULT '',
    added REAL
);
CREATE INDEX IF NOT EXISTS games_system ON games(system);
"""

PUBLIC_FIELDS = ("id", "system", "title", "tags", "region", "description", "year", "genre", "players",
                 "developer", "favorite", "play_count", "last_played", "playtime", "rel", "size")


def game_id(system: str, rel: str) -> str:
    return hashlib.sha1(f"{system}/{rel}".encode("utf-8")).hexdigest()[:12]


# Nummern vor dem Titel aus nummerierten ROM-Sets: "0123 - Titel", "[0123] Titel", "#123 Titel", "0123_Titel"
_NUM_PREFIX = re.compile(r"^\s*(?:[\[(]\d{1,5}[\])]|#\d{1,5}|\d{1,5}\s*[-–._)]|\d{1,5}_|\d{3,5}(?=\s))\s*")


def number_prefix(stem: str) -> str | None:
    """Liefert die Nummer am Anfang (mit Trenner), wenn danach noch ein Titel kommt."""
    m = _NUM_PREFIX.match(stem)
    if not m or not re.search(r"[A-Za-zÄÖÜäöü]", _TAG_RE.sub("", stem[m.end():])):
        return None
    return m.group(0)


def strip_number_prefix(stem: str) -> str:
    p = number_prefix(stem)
    return stem[len(p):].strip() if p else stem


def numbered_set(stems: list[str]) -> bool:
    """Nummeriertes ROM-Set? Dann tragen (fast) alle Dateien eine Nummer vorne. Einzelne Spiele
    wie "1080 Snowboarding" oder "1942" in normalen Sammlungen bleiben so unangetastet."""
    hits = sum(1 for s in stems if number_prefix(s))
    return hits >= 2 and hits >= 0.6 * len(stems)


def _obvious_number(stem: str) -> bool:
    """"0042 - Titel": vierstellig mit führender Null ist nie Teil eines Spielnamens."""
    p = number_prefix(stem)
    return bool(p) and bool(re.match(r"^\s*[\[(#]?0\d{3,4}", p))


def _same_number(stem: str, name: str) -> bool:
    """Trägt der Name aus der gamelist dieselbe Nummer vorne wie die Datei („0428 …“)?"""
    a, b = number_prefix(stem), number_prefix(name)
    da, db = re.sub(r"\D", "", a or ""), re.sub(r"\D", "", b or "")
    return bool(da) and da == db


def gamelist_title(stem: str, name: str, numbered: bool) -> str:
    """Name aus der gamelist ohne Sammlungsnummer: „0428 Super Mario 64“ -> „Super Mario 64“.
    „1080 Snowboarding“ bleibt – außer in einem nummerierten Set mit derselben Nummer an der Datei."""
    if _obvious_number(name) or (numbered and _same_number(stem, name)):
        return strip_number_prefix(name)
    return name


_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")


_GENERIC_DIRS = {"usa", "us", "europe", "eu", "eur", "japan", "jp", "jpn", "germany", "de", "ger", "world", "pal",
                 "ntsc", "games", "game", "roms", "rom", "spiele", "disc", "discs", "cd", "cds", "multi", "multidisc",
                 "hacks", "hack", "homebrew", "translations", "translated", "unlicensed", "beta", "demos", "misc",
                 "other", "new", "neu", "favorites", "favoriten", "chd", "iso", "bin", "cue", "m3u", "pbp"}


def _game_folder(name: str) -> bool:
    """Ist der Ordner nach einem Spiel benannt (und nicht 'USA', 'Disc' oder 'A')?"""
    key = re.sub(r"[^a-z0-9]+", " ", _TAG_RE.sub("", name).lower()).strip()
    return len(key) > 3 and key not in _GENERIC_DIRS and not key.isdigit()


def clean_title(stem: str) -> tuple[str, list[str]]:
    """'Super Mario 64 (USA) [!]' -> ('Super Mario 64', ['USA', '!'])"""
    tags = [t.strip() for t in _TAG_RE.findall(stem)]
    title = _TAG_RE.sub("", stem).strip()
    title = re.sub(r"\s{2,}", " ", title).replace("_", " ").strip(" -")
    if title and not re.search(r"[\s.-]", title) and len(title) > 4:
        title = _CAMEL.sub(" ", title)  # SuperMarioWorld -> Super Mario World
    # "Legend of Zelda, The" -> "The Legend of Zelda"
    m = re.match(r"^(.*), (The|A|An|Der|Die|Das)( - .*)?$", title)
    if m:
        title = f"{m.group(2)} {m.group(1)}{m.group(3) or ''}"
    return title or stem, tags


def region_from_tags(tags: Iterable[str]) -> str:
    for t in tags:
        for part in re.split(r"[,\s]+", t.lower()):
            if part in REGION_TAGS:
                return REGION_TAGS[part]
    return ""


def sort_key(title: str) -> str:
    t = title.lower()
    for art in ("the ", "a ", "an ", "der ", "die ", "das "):
        if t.startswith(art):
            t = t[len(art):]
            break
    return re.sub(r"[^a-z0-9äöüß ]", "", t)


@dataclass
class GamelistEntry:
    name: str = ""
    desc: str = ""
    year: str = ""
    genre: str = ""
    players: str = ""
    developer: str = ""


def parse_gamelist(path: Path) -> dict[str, GamelistEntry]:
    """ES-DE/EmulationStation gamelist.xml -> {relativer Pfad: Eintrag}"""
    out: dict[str, GamelistEntry] = {}
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as exc:
        log.warning("gamelist %s nicht lesbar: %s", path, exc)
        return out
    for g in root.iter("game"):
        p = (g.findtext("path") or "").strip()
        if not p:
            continue
        rel = p[2:] if p.startswith("./") else p
        date = (g.findtext("releasedate") or "").strip()
        out[rel] = GamelistEntry(
            name=(g.findtext("name") or "").strip(),
            desc=(g.findtext("desc") or "").strip(),
            year=date[:4] if len(date) >= 4 and date[:4].isdigit() else "",
            genre=(g.findtext("genre") or "").strip(),
            players=(g.findtext("players") or "").strip(),
            developer=(g.findtext("developer") or "").strip(),
        )
    return out


def _referenced_files(index_file: Path) -> set[str]:
    """Dateien, die von .m3u/.cue/.gdi referenziert werden (diese werden ausgeblendet)."""
    refs: set[str] = set()
    try:
        text = index_file.read_text("utf-8", errors="ignore")
    except OSError:
        return refs
    suffix = index_file.suffix.lower()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if suffix == ".cue":
            m = re.match(r'FILE\s+"?(.+?)"?\s+\w+$', line, re.I)
            if m:
                refs.add((index_file.parent / m.group(1)).resolve().as_posix())
        elif suffix == ".gdi":
            parts = line.split()
            if len(parts) >= 5:
                refs.add((index_file.parent / parts[4].strip('"')).resolve().as_posix())
        else:  # m3u
            refs.add((index_file.parent / line).resolve().as_posix())
    return refs


def find_rom_files(system: System, folder: Path) -> list[Path]:
    exts = set(system.extensions)
    files: list[Path] = []
    for p in sorted(folder.rglob("*")):
        if any(part.lower() in SKIP_DIRS or part.startswith(".") for part in p.relative_to(folder).parts[:-1]):
            continue
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in exts:
            files.append(p)
    if system.multi_disc or any(f.suffix.lower() in (".cue", ".gdi", ".m3u", ".ccd") for f in files):
        hidden: set[str] = set()
        for f in files:
            if f.suffix.lower() in (".m3u", ".cue", ".gdi"):
                hidden |= _referenced_files(f)
            if f.suffix.lower() == ".ccd":
                hidden.add(f.with_suffix(".img").resolve().as_posix())
        files = [f for f in files if f.resolve().as_posix() not in hidden]
    return files


class Library:
    def __init__(self, db_path: Path, settings):
        self.settings = settings
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self.scanning = False
        self.last_scan: float | None = None
        self.last_scan_stats: dict[str, Any] = {}

    # ---------- Scan ----------
    def system_folders(self) -> dict[str, list[Path]]:
        root = Path(self.settings.get("paths", "roms"))
        result: dict[str, list[Path]] = {}
        if not root.is_dir():
            return result
        for child in sorted(root.iterdir()):
            if child.is_dir():
                sysdef = BY_FOLDER.get(child.name.lower())
                if sysdef:
                    result.setdefault(sysdef.id, []).append(child)
        return result

    def _gamelist_for(self, system: System, folder: Path) -> dict[str, GamelistEntry]:
        candidates = [folder / "gamelist.xml"]
        gl_roots = [self.settings.get("paths", "esde_gamelists"),
                    str(Path(self.settings.get("paths", "roms")).parent / "gamelists")]
        for gl_root in dict.fromkeys(g for g in gl_roots if g):
            candidates += [Path(gl_root) / folder.name / "gamelist.xml", Path(gl_root) / system.id / "gamelist.xml"]
        merged: dict[str, GamelistEntry] = {}
        for c in candidates:
            if c.is_file():
                merged.update(parse_gamelist(c))
        return merged

    def scan(self) -> dict[str, Any]:
        with self._lock:
            if self.scanning:
                return {"status": "läuft bereits"}
            self.scanning = True
        started = time.time()
        stats = {"added": 0, "updated": 0, "removed": 0, "total": 0, "systems": {}}
        try:
            seen: set[str] = set()
            enabled = self.settings.section("systems")
            for sys_id, folders in self.system_folders().items():
                system = BY_ID[sys_id]
                if not enabled.get(sys_id, {}).get("enabled", True):
                    continue
                count = 0
                for folder in folders:
                    gamelist = self._gamelist_for(system, folder)
                    files = find_rom_files(system, folder)
                    numbered = numbered_set([f.stem for f in files])
                    per_dir: dict[Path, int] = {}
                    for f in files:
                        per_dir[f.parent] = per_dir.get(f.parent, 0) + 1
                    for f in files:
                        rel = f.relative_to(folder).as_posix()
                        gid = game_id(sys_id, f"{folder.name}/{rel}")
                        seen.add(gid)
                        name = strip_number_prefix(f.stem) if numbered or _obvious_number(f.stem) else f.stem
                        if system.id == "arcade":
                            name = arcade.full_name(f.stem) or name   # sf2 -> Street Fighter II …
                        elif f.parent != folder and per_dir[f.parent] == 1 and _game_folder(f.parent.name):
                            name = f.parent.name   # psx/Final Fantasy VII/FF7_CD1.cue -> Ordnername
                        title, tags = clean_title(name)
                        meta = gamelist.get(rel, GamelistEntry())
                        if meta.name:
                            title = gamelist_title(f.stem, meta.name, numbered)
                        st = f.stat()
                        row = dict(id=gid, system=sys_id, path=str(f), rel=f"{folder.name}/{rel}", stem=f.stem,
                                   title=title, sort=sort_key(title), tags=", ".join(tags),
                                   region=region_from_tags(tags), size=st.st_size, mtime=st.st_mtime,
                                   description=meta.desc, year=meta.year, genre=meta.genre,
                                   players=meta.players, developer=meta.developer)
                        if self._upsert(row):
                            stats["added"] += 1
                        else:
                            stats["updated"] += 1
                        count += 1
                stats["systems"][sys_id] = count
            with self._lock:
                existing = [r["id"] for r in self._db.execute("SELECT id FROM games")]
                gone = [g for g in existing if g not in seen]
                self._db.executemany("DELETE FROM games WHERE id=?", [(g,) for g in gone])
                self._db.commit()
            stats["removed"] = len(gone)
            stats["total"] = len(seen)
            stats["seconds"] = round(time.time() - started, 2)
            self.last_scan = time.time()
            self.last_scan_stats = stats
            log.info("Scan fertig: %s", stats)
            return stats
        finally:
            self.scanning = False

    def _upsert(self, row: dict) -> bool:
        with self._lock:
            cur = self._db.execute("SELECT id FROM games WHERE id=?", (row["id"],)).fetchone()
            if cur:
                sets = ", ".join(f"{k}=:{k}" for k in row if k != "id")
                self._db.execute(f"UPDATE games SET {sets} WHERE id=:id", row)
                return False
            row = dict(row, added=time.time())
            cols = ", ".join(row)
            vals = ", ".join(f":{k}" for k in row)
            self._db.execute(f"INSERT INTO games ({cols}) VALUES ({vals})", row)
            return True

    # ---------- Abfragen ----------
    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args)]

    @staticmethod
    def public(row: dict) -> dict:
        return {k: row.get(k) for k in PUBLIC_FIELDS}

    def _runahead_auto(self, system_id: str) -> int:
        """Bilder Run-Ahead, die „Vorgabe“ für diese Konsole bedeutet (0 = aus)."""
        from .retroarch import RUNAHEAD_SYSTEMS
        ra = self.settings.section("retroarch")
        if not ra.get("runahead") or system_id not in RUNAHEAD_SYSTEMS:
            return 0
        return max(1, min(3, int(ra.get("runahead_frames", 1) or 1)))

    def systems_summary(self) -> list[dict]:
        counts = {r["system"]: r["n"] for r in self._rows("SELECT system, COUNT(*) AS n FROM games GROUP BY system")}
        folders = self.system_folders()
        enabled = self.settings.section("systems")
        out = []
        for s in sorted(SYSTEMS, key=lambda x: x.order):
            out.append({
                "id": s.id, "name": s.name, "short": s.short, "maker": s.maker, "year": s.year,
                "colors": list(s.colors), "games": counts.get(s.id, 0),
                "folder": [str(f) for f in folders.get(s.id, [])],
                "enabled": enabled.get(s.id, {}).get("enabled", True),
                "core": enabled.get(s.id, {}).get("core", s.default_core),
                "runahead": enabled.get(s.id, {}).get("runahead", "auto"),
                "runahead_auto": self._runahead_auto(s.id),
                "cores": [{"id": c.id, "name": c.name, "note": c.note} for c in s.cores],
                "bios": [{"file": b.file, "required": b.required, "note": b.note} for b in s.bios],
                "extensions": list(s.extensions),
            })
        return out

    def games(self, system: str | None = None, q: str | None = None, favorites: bool = False,
              limit: int = 5000) -> list[dict]:
        sql = "SELECT * FROM games WHERE 1=1"
        args: list[Any] = []
        if system:
            sql += " AND system=?"
            args.append(system)
        if favorites:
            sql += " AND favorite=1"
        if q:
            sql += " AND title LIKE ?"
            args.append(f"%{q}%")
        sql += " ORDER BY sort LIMIT ?"
        args.append(limit)
        return [self.public(r) for r in self._rows(sql, tuple(args))]

    def all_rows(self) -> list[dict]:
        """Alle Spiele mit internen Feldern (Pfade) – für den Cover-Index der TV-App."""
        return self._rows("SELECT * FROM games ORDER BY sort")

    def recent(self, limit: int = 12) -> list[dict]:
        return [self.public(r) for r in self._rows(
            "SELECT * FROM games WHERE last_played IS NOT NULL ORDER BY last_played DESC LIMIT ?", (limit,))]

    def get(self, gid: str) -> dict | None:
        rows = self._rows("SELECT * FROM games WHERE id=?", (gid,))
        return rows[0] if rows else None

    def set_favorite(self, gid: str, fav: bool) -> None:
        with self._lock:
            self._db.execute("UPDATE games SET favorite=? WHERE id=?", (1 if fav else 0, gid))
            self._db.commit()

    def set_cover(self, gid: str, cover: str) -> None:
        with self._lock:
            self._db.execute("UPDATE games SET cover=? WHERE id=?", (cover, gid))
            self._db.commit()

    def record_play(self, gid: str, seconds: int) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE games SET play_count=play_count+1, last_played=?, playtime=playtime+? WHERE id=?",
                (time.time(), max(0, int(seconds)), gid))
            self._db.commit()

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM games").fetchone()[0]
