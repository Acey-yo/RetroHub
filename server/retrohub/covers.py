"""Cover & Screenshots: vorhandene ES-DE-Medien nutzen, sonst libretro-thumbnails laden."""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import re
import unicodedata
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote

import httpx

from .config import DATA_DIR
from .library import strip_number_prefix
from .systems import BY_ID

log = logging.getLogger("retrohub.covers")

COVER_DIR = DATA_DIR / "covers"
SNAP_DIR = DATA_DIR / "snaps"
UPLOAD_DIR = DATA_DIR / "uploads"
THUMB_DIR = DATA_DIR / "cache" / "thumbs"
THUMB_WIDTHS = (64, 160, 240, 320, 400, 480, 640)
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
THUMBS_BASE = "https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/{kind}/{name}.png"
# Verzeichnislisten aller vorhandenen Bilder (dieselben Dateien wie libretro-thumbnails)
THUMBS_SERVER = "https://thumbnails.libretro.com/{system}/{kind}/"
GITHUB_TREES = "https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/{ref}"
INDEX_DIR = DATA_DIR / "cache" / "thumbindex"
INDEX_MAX_AGE = 7 * 86400

ESDE_COVER_KINDS = ("covers", "3dboxes", "miximages", "titlescreens", "screenshots")
ESDE_SNAP_KINDS = ("screenshots", "titlescreens", "fanart")


def thumb_name(stem: str) -> str:
    """libretro-thumbnails ersetzt diese Zeichen durch '_'."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", stem)


def _variants(stem: str) -> list[str]:
    out = [stem]
    no_disc = re.sub(r"\s*\((Disc|Disk|CD)\s*\d+[^)]*\)", "", stem, flags=re.I).strip()
    if no_disc != stem:
        out.append(no_disc)
    no_rev = re.sub(r"\s*\((Rev|v)\s*[\w.]+\)", "", no_disc, flags=re.I).strip()
    if no_rev not in out:
        out.append(no_rev)
    return out


_TAGS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_ARTICLE_END = re.compile(r"^(.*?),\s*(the|a|an|der|die|das|le|la|les)(\s+-.*)?$")
_BAD_TAGS = {"beta", "proto", "prototype", "demo", "sample", "kiosk", "hack", "pirate", "unl", "aftermarket",
             "bootleg", "promo"}
_FILLER_WORDS = {"version", "edition", "the", "game"}
# Reihenfolge, wenn das ROM selbst keine Region verrät
_REGION_ORDER = ["germany", "europe", "world", "usa", "japan"]
_REGION_ALIASES = {"e": "europe", "eu": "europe", "eur": "europe", "u": "usa", "us": "usa", "j": "japan",
                   "jp": "japan", "jpn": "japan", "g": "germany", "ger": "germany", "de": "germany", "w": "world"}


_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10",
          "xi": "11", "xii": "12", "xiii": "13", "xiv": "14", "xv": "15", "xvi": "16"}
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")


def base_key(name: str) -> str:
    """Grundtitel zum Vergleichen: ohne Nummer, Tags, Artikel, Akzente und Satzzeichen;
    römische Zahlen als Ziffern (Final Fantasy VII = Final Fantasy 7)."""
    n = strip_number_prefix(name)
    n = _TAGS.sub("", n).strip()
    if n and not re.search(r"[\s_.-]", n):
        n = _CAMEL.sub(" ", n)  # SuperMarioWorld -> Super Mario World
    n = n.replace("_", " ")
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    m = _ARTICLE_END.match(n.strip())
    if m:
        n = f"{m.group(2)} {m.group(1)}{m.group(3) or ''}"
    n = re.sub(r"[^a-z0-9]+", " ", n).strip()
    n = " ".join(_ROMAN.get(w, w) for w in n.split())
    return re.sub(r"^(the|a|an) ", "", n)


def _tag_words(name: str) -> set[str]:
    words: set[str] = set()
    for t in re.findall(r"[\(\[]([^\)\]]*)[\)\]]", name):
        for w in re.split(r"[,\s]+", t.lower()):
            if w:
                words.add(_REGION_ALIASES.get(w, w))
    return words


def _digits(key: str) -> list[str]:
    return re.findall(r"\d+", key)


class ThumbIndex:
    """Alle Bildnamen einer Konsole – findet zum ROM-Namen das passende Bild."""

    def __init__(self, names: list[str]):
        self.names = set(names)
        self.by_key: dict[str, list[str]] = {}
        self.by_main: dict[str, set[str]] = {}   # Haupttitel ohne Untertitel -> volle Schlüssel
        for n in names:
            k = base_key(n)
            self.by_key.setdefault(k, []).append(n)
            main = _TAGS.sub("", n).split(" - ")[0]
            if main != _TAGS.sub("", n):
                self.by_main.setdefault(base_key(main), set()).add(k)
        self.keys = list(self.by_key)

    def match(self, stem: str) -> str | None:
        for v in (stem, strip_number_prefix(stem)):
            if thumb_name(v) in self.names:
                return thumb_name(v)
        key = base_key(stem)
        if not key:
            return None
        cands = self.by_key.get(key) or self._by_main_title(key)
        if not cands:
            # kleine Abweichungen ("Castlevania Aria of Sorrow" / "Castlevania - Aria of Sorrow"),
            # Fortsetzungsnummern müssen passen
            close = [c for c in difflib.get_close_matches(key, self.keys, n=4, cutoff=0.88)
                     if _digits(c) == _digits(key)]
            if not close:
                # "Pokemon Ruby" -> "Pokemon - Ruby Version": nur Füllwörter fehlen
                words = set(key.split())
                close = sorted((c for c in self.keys
                                if words <= set(c.split()) and set(c.split()) - words <= _FILLER_WORDS),
                               key=len)
            if not close:
                return None
            cands = self.by_key[close[0]]
        rom_tags = _tag_words(stem)
        rom_regions = [r for r in _REGION_ORDER if r in rom_tags]
        prefs = rom_regions + [r for r in _REGION_ORDER if r not in rom_regions]
        rom_bad = rom_tags & _BAD_TAGS

        def score(n: str) -> float:
            tags = _tag_words(n)
            sc = 0.0
            for i, r in enumerate(prefs):
                if r in tags:
                    sc += 100 - i * 10
                    break
            if (tags & _BAD_TAGS) - rom_bad:
                sc -= 300
            return sc - len(n) * 0.1

        return max(cands, key=score)


    def _by_main_title(self, key: str) -> list[str] | None:
        """"Crash Bandicoot 2" -> "Crash Bandicoot 2 - Cortex Strikes Back": nur wenn eindeutig."""
        full = self.by_main.get(key)
        if not full or len(key.split()) < 2:
            return None
        if len(full) > 1:
            # japanische Sonderausgaben zählen nicht, wenn es eine westliche gibt
            western = {k for k in full if any(_region_rank(n) for n in self.by_key[k])}
            if len(western) == 1 or (western and _digits(key)):
                full = {max(western, key=lambda k: max(_region_rank(n) for n in self.by_key[k]))}
            else:
                return None
        return self.by_key[next(iter(full))]

    def suggest(self, query: str, limit: int = 12) -> list[str]:
        """Ähnlichste Bildnamen zu einem Suchbegriff – für die Auswahl von Hand."""
        key = base_key(query)
        if not key:
            return []
        words = set(key.split())
        scored: dict[str, float] = {}
        digits = _digits(key)
        for k in difflib.get_close_matches(key, self.keys, n=40, cutoff=0.45):
            scored[k] = difflib.SequenceMatcher(None, key, k).ratio() - (0 if _digits(k) == digits else 0.2)
        strong = {w for w in words if len(w) >= 3 and not w.isdigit()} - _FILLER_WORDS
        for k in self.keys:
            kw = set(k.split())
            if words <= kw:
                sc = 0.7 + 0.3 * len(words) / max(len(kw), 1) + (0.15 if _digits(k) == digits else 0)
            elif strong and strong & kw:
                # "Zelda3" findet alle Zelda-Spiele
                sc = 0.45 + 0.35 * len(strong & kw) / len(strong) + 0.1 * len(strong & kw) / len(kw)
            else:
                continue
            scored[k] = max(scored.get(k, 0), sc)
        out: list[str] = []
        for k in sorted(scored, key=lambda x: (-scored[x], len(x)))[:limit]:
            out += sorted(self.by_key[k], key=lambda n: (-_region_rank(n), len(n)))[:2]
        return out[:limit]


def _region_rank(name: str) -> int:
    tags = _tag_words(name)
    for i, r in enumerate(_REGION_ORDER):
        if r in tags:
            return len(_REGION_ORDER) - i
    return 0


def candidate_names(game: dict) -> list[str]:
    """Namen, unter denen das Spiel bei libretro-thumbnails stehen könnte: Dateiname, voller
    Arcade-Name, Titel (z. B. aus gamelist.xml) und der Ordner, wenn das Spiel in einem Unterordner liegt."""
    from . import arcade
    rel = Path(game["rel"])
    names = [rel.stem]
    if game["system"] == "arcade":
        full = arcade.full_name(rel.stem)
        if full:
            names.insert(0, full)
    if game.get("title"):
        names.append(game["title"])
    if len(rel.parts) > 2:  # <konsole>/<Spielordner>/<datei>
        names.append(rel.parts[-2])
    return list(dict.fromkeys(n for n in names if n))


class Covers:
    def __init__(self, settings, library):
        self.settings = settings
        self.library = library
        for d in (COVER_DIR, SNAP_DIR, UPLOAD_DIR):
            d.mkdir(parents=True, exist_ok=True)
        self.fetching = False
        self.progress = {"done": 0, "total": 0, "found": 0}
        self._index: dict[str, int] = {}
        self._index_time = 0.0
        self._index_lock = threading.Lock()

    def invalidate(self) -> None:
        """Cover-Index neu aufbauen lassen (nach Scan, Download oder Upload)."""
        self._index_time = 0.0

    def snap_versions(self) -> dict[str, int]:
        """Spiel-ID -> Änderungszeit des geladenen Spielbilds (nur eigene Snaps, schnell)."""
        out: dict[str, int] = {}
        try:
            for e in os.scandir(SNAP_DIR):
                if e.is_file() and e.name.endswith(".png"):
                    out[e.name[:-4]] = int(e.stat().st_mtime)
        except OSError:
            pass
        return out

    def versions(self, games: list[dict], max_age: float = 300) -> dict[str, int]:
        """Spiel-ID -> Änderungszeit des Covers (0 = keins). Für tausende Spiele schnell, weil jedes
        Verzeichnis nur einmal gelesen wird; das Ergebnis wird zwischengespeichert."""
        with self._index_lock:
            if self._index_time and time.time() - self._index_time < max_age and \
                    all(g["id"] in self._index for g in games):
                return self._index
            listings: dict[str, dict[str, int] | None] = {}

            def is_file(path: Path) -> bool:
                d = str(path.parent)
                if d not in listings:
                    try:
                        listings[d] = {e.name: 1 for e in os.scandir(d) if e.is_file()}
                    except OSError:
                        listings[d] = None
                names = listings[d]
                return bool(names) and path.name in names

            index: dict[str, int] = {}
            for g in games:
                p = self.cover_path(g, is_file)
                if p is None:
                    index[g["id"]] = 0
                    continue
                try:
                    index[g["id"]] = int(p.stat().st_mtime)
                except OSError:
                    index[g["id"]] = 0
            self._index, self._index_time = index, time.time()
            return index

    def thumbnail(self, src: Path, width: int) -> tuple[Path, str]:
        """Verkleinerte Fassung (WebP, Transparenz bleibt) für TV-App und Couch – im Cache."""
        width = min(THUMB_WIDTHS, key=lambda w: abs(w - width))
        try:
            from PIL import Image, features
        except ImportError:
            return src, ""
        webp = features.check("webp")
        mtime = int(src.stat().st_mtime)
        key = re.sub(r"[^A-Za-z0-9]", "_", str(src))[-80:]
        dest = THUMB_DIR / f"{key}-{mtime}-{width}.{'webp' if webp else 'png'}"
        media = "image/webp" if webp else "image/png"
        if dest.is_file():
            return dest, media
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im.draft("RGB", (width * 2, width * 3))  # JPEG: schneller verkleinert dekodieren
            im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
            im.thumbnail((width, int(width * 1.6)), Image.LANCZOS)
            tmp = dest.with_suffix(".tmp")
            if webp:
                im.save(tmp, "WEBP", quality=82, method=4)
            else:
                im.save(tmp, "PNG", optimize=False)
            os.replace(tmp, dest)
        return dest, media

    def backdrop(self, src: Path) -> Path:
        """Stark weichgezeichnete, kleine 16:9-Fassung als Bildschirmhintergrund der TV-App.
        Der Fernseher skaliert sie nur noch hoch – das kostet dort keine Rechenzeit."""
        from PIL import Image, ImageEnhance, ImageFilter
        mtime = int(src.stat().st_mtime)
        key = re.sub(r"[^A-Za-z0-9]", "_", str(src))[-80:]
        dest = THUMB_DIR / f"{key}-{mtime}-backdrop.jpg"
        if dest.is_file():
            return dest
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im.draft("RGB", (320, 320))
            im = im.convert("RGBA")
            # Transparente Ränder (3D-Boxen) auf Schwarz legen, sonst werden sie grau
            bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
            im = Image.alpha_composite(bg, im).convert("RGB")
            w, h = im.size
            tw, th = 192, 108
            scale = max(tw / w, th / h)
            im = im.resize((max(tw, round(w * scale)), max(th, round(h * scale))), Image.BILINEAR)
            left, top = (im.width - tw) // 2, (im.height - th) // 2
            im = im.crop((left, top, left + tw, top + th))
            im = ImageEnhance.Color(im).enhance(1.35)
            im = im.filter(ImageFilter.GaussianBlur(9))
            tmp = dest.with_suffix(".tmp")
            im.save(tmp, "JPEG", quality=78, optimize=True)
            os.replace(tmp, dest)
        return dest

    def _esde_lookup(self, game: dict, kinds: tuple[str, ...],
                     is_file: Callable[[Path], bool] = Path.is_file) -> Path | None:
        media_roots = [self.settings.get("paths", "esde_media"),
                       str(Path(self.settings.get("paths", "roms")).parent / "media")]
        folder, _, rel = game["rel"].partition("/")
        rel_noext = str(Path(rel).with_suffix(""))
        roots: list[Path] = []
        for media_root in dict.fromkeys(m for m in media_roots if m):
            roots += [Path(media_root) / folder, Path(media_root) / game["system"]]
        rom_folder = Path(game["path"]).parents[len(Path(rel).parts) - 1]
        roots += [rom_folder / "media", rom_folder / "downloaded_media"]
        for root in roots:
            for kind in kinds:
                for ext in IMG_EXT:
                    p = root / kind / f"{rel_noext}{ext}"
                    if is_file(p):
                        return p
        # klassisches EmulationStation: images/<stem>-image.png
        for ext in IMG_EXT:
            p = rom_folder / "images" / f"{Path(rel).stem}-image{ext}"
            if is_file(p):
                return p
        return None

    def cover_path(self, game: dict, is_file: Callable[[Path], bool] = Path.is_file) -> Path | None:
        if game.get("cover") and Path(game["cover"]).is_file():
            return Path(game["cover"])
        p = self._esde_lookup(game, ESDE_COVER_KINDS, is_file)
        if p:
            return p
        cached = COVER_DIR / f"{game['id']}.png"
        return cached if is_file(cached) else None

    def snap_path(self, game: dict) -> Path | None:
        p = self._esde_lookup(game, ESDE_SNAP_KINDS)
        if p:
            return p
        cached = SNAP_DIR / f"{game['id']}.png"
        return cached if cached.is_file() else None

    async def save_upload(self, gid: str, data: bytes, suffix: str) -> Path:
        suffix = suffix.lower() if suffix.lower() in IMG_EXT else ".png"
        dest = UPLOAD_DIR / f"{gid}{suffix}"
        dest.write_bytes(data)
        self.library.set_cover(gid, str(dest))
        self.invalidate()
        return dest

    async def fetch_missing(self, system: str | None = None, include_snaps: bool = True) -> dict:
        if self.fetching:
            return self.progress
        self.fetching = True
        try:
            games = [self.library.get(g["id"]) for g in self.library.games(system=system)]
            todo = [g for g in games if g and BY_ID[g["system"]].thumbs and
                    (self.cover_path(g) is None or (include_snaps and self.snap_path(g) is None))]
            self.progress = {"done": 0, "total": len(todo), "found": 0}
            if not todo:
                return self.progress
            kinds = ("Named_Boxarts", "Named_Titles", "Named_Snaps") if include_snaps else ("Named_Boxarts", "Named_Titles")
            async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                         headers={"User-Agent": "RetroHub"}) as client:
                indexes: dict[tuple[str, str], ThumbIndex | None] = {}
                for repo in sorted({BY_ID[g["system"]].thumbs for g in todo}):
                    for kind in kinds:
                        indexes[(repo, kind)] = await self._load_index(client, repo, kind)
                sem = asyncio.Semaphore(4)

                async def one(g: dict) -> None:
                    async with sem:
                        repo = BY_ID[g["system"]].thumbs
                        names = candidate_names(g)
                        found = False
                        if self.cover_path(g) is None:
                            # erst die Hülle, sonst das Titelbild – besser als gar nichts
                            for kind in ("Named_Boxarts", "Named_Titles"):
                                found = await self._fetch_any(client, repo, kind, names, indexes.get((repo, kind)),
                                                              COVER_DIR / f"{g['id']}.png")
                                if found:
                                    break
                        if include_snaps and self.snap_path(g) is None:
                            await self._fetch_any(client, repo, "Named_Snaps", names,
                                                  indexes.get((repo, "Named_Snaps")), SNAP_DIR / f"{g['id']}.png")
                        self.progress["done"] += 1
                        if found:
                            self.progress["found"] += 1
                await asyncio.gather(*(one(g) for g in todo))
            log.info("Cover: %s von %s gefunden", self.progress["found"], self.progress["total"])
            return self.progress
        finally:
            self.fetching = False
            self.invalidate()

    async def _load_index(self, client: httpx.AsyncClient, repo: str, kind: str) -> ThumbIndex | None:
        """Liste aller Bilder einer Konsole – einmal pro Woche geladen, sonst aus dem Cache."""
        cache = INDEX_DIR / f"{repo}-{kind}.json"
        try:
            if cache.is_file() and time.time() - cache.stat().st_mtime < INDEX_MAX_AGE:
                return ThumbIndex(json.loads(cache.read_text("utf-8")))
        except (OSError, ValueError):
            pass
        names = await self._list_server(client, repo, kind) or await self._list_github(client, repo, kind)
        if not names:
            log.warning("Keine Bildliste für %s/%s – suche nur nach exaktem Namen", repo, kind)
            if cache.is_file():  # alte Liste ist besser als keine
                try:
                    return ThumbIndex(json.loads(cache.read_text("utf-8")))
                except (OSError, ValueError):
                    return None
            return None
        INDEX_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(sorted(names)), "utf-8")
        return ThumbIndex(names)

    async def _list_server(self, client: httpx.AsyncClient, repo: str, kind: str) -> list[str]:
        url = THUMBS_SERVER.format(system=quote(repo.replace("_", " ")), kind=kind)
        try:
            r = await client.get(url)
            if r.status_code != 200:
                return []
            return [unquote(h)[:-4] for h in re.findall(r'href="([^"?/][^"]*\.png)"', r.text)]
        except httpx.HTTPError as exc:
            log.debug("Bildliste %s: %s", url, exc)
            return []

    async def _list_github(self, client: httpx.AsyncClient, repo: str, kind: str) -> list[str]:
        try:
            r = await client.get(GITHUB_TREES.format(repo=repo, ref="master"))
            if r.status_code != 200:
                return []
            sub = next((t["sha"] for t in r.json().get("tree", []) if t.get("path") == kind), None)
            if not sub:
                return []
            r = await client.get(GITHUB_TREES.format(repo=repo, ref=sub))
            if r.status_code != 200:
                return []
            return [t["path"][:-4] for t in r.json().get("tree", []) if t.get("path", "").endswith(".png")]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.debug("Bildliste GitHub %s/%s: %s", repo, kind, exc)
            return []

    async def _fetch_any(self, client: httpx.AsyncClient, repo: str, kind: str, names: list[str],
                         index: ThumbIndex | None, dest: Path) -> bool:
        for name in names:
            if await self._fetch(client, repo, kind, name, index, dest):
                return True
        return False

    # ---------- Auswahl von Hand ----------
    def missing(self) -> list[dict]:
        """Spiele ohne Cover (für die Liste in den Einstellungen)."""
        out = []
        for g in self.library.games():
            full = self.library.get(g["id"])
            if full and self.cover_path(full) is None:
                out.append({"id": g["id"], "title": g["title"], "system": g["system"], "rel": full["rel"]})
        return out

    async def suggest(self, gid: str, query: str | None = None) -> dict:
        g = self.library.get(gid)
        if not g:
            return {"items": []}
        repo = BY_ID[g["system"]].thumbs
        if not repo:
            return {"items": []}
        names = [query] if query else candidate_names(g)
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "RetroHub"}) as client:
            items: list[dict] = []
            for kind in ("Named_Boxarts", "Named_Titles"):
                index = await self._load_index(client, repo, kind)
                if index is None:
                    continue
                seen: list[str] = []
                for n in names:
                    for hit in await asyncio.to_thread(index.suggest, n, 12):
                        if hit not in seen:
                            seen.append(hit)
                items += [{"kind": kind, "name": n} for n in seen[:12]]
                if kind == "Named_Boxarts" and len(seen) >= 4:
                    break
        return {"repo": repo, "system": g["system"], "query": names[0], "items": items[:16]}

    async def preview(self, system: str, kind: str, name: str) -> Path | None:
        repo = BY_ID[system].thumbs if system in BY_ID else ""
        if not repo or kind not in ("Named_Boxarts", "Named_Titles", "Named_Snaps"):
            return None
        import hashlib
        dest = THUMB_DIR / "preview" / (hashlib.sha1(f"{repo}/{kind}/{name}".encode()).hexdigest() + ".png")
        if dest.is_file():
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "RetroHub"}) as client:
            ok = await self._download(client, repo, kind, name, dest)
        return dest if ok else None

    async def pick(self, gid: str, kind: str, name: str) -> bool:
        g = self.library.get(gid)
        if not g:
            return False
        src = await self.preview(g["system"], kind, name)
        if not src:
            return False
        dest = UPLOAD_DIR / f"{gid}.png"
        for old in UPLOAD_DIR.glob(f"{gid}.*"):
            old.unlink(missing_ok=True)
        dest.write_bytes(src.read_bytes())
        self.library.set_cover(gid, str(dest))
        self.invalidate()
        return True

    async def _fetch(self, client: httpx.AsyncClient, repo: str, kind: str, stem: str,
                     index: ThumbIndex | None, dest: Path) -> bool:
        if index is not None:
            name = await asyncio.to_thread(index.match, stem)
            # Die Liste ist vollständig: ohne Treffer gibt es das Bild nicht
            return bool(name) and await self._download(client, repo, kind, name, dest)
        return await self._try(client, repo, kind, stem, dest)

    async def _download(self, client: httpx.AsyncClient, repo: str, kind: str, name: str, dest: Path,
                        depth: int = 0) -> bool:
        url = THUMBS_BASE.format(repo=repo, kind=kind, name=quote(name))
        try:
            r = await client.get(url)
        except httpx.HTTPError as exc:
            log.debug("Cover-Fehler %s: %s", url, exc)
            return False
        if r.status_code != 200:
            return False
        if r.content[:4] == b"\x89PNG":
            dest.write_bytes(r.content)
            return True
        # libretro-thumbnails nutzt Git-Verknüpfungen: dann steht hier nur der Zielname
        target = r.content[:300].decode("utf-8", "ignore").strip()
        if depth < 2 and target.endswith(".png") and "\n" not in target:
            path = (Path(kind) / target).as_posix()
            parts: list[str] = []
            for part in path.split("/"):
                if part == "..":
                    parts = parts[:-1]
                elif part and part != ".":
                    parts.append(part)
            if len(parts) == 2:
                return await self._download(client, repo, parts[0], parts[1][:-4], dest, depth + 1)
        return False

    async def _try(self, client: httpx.AsyncClient, repo: str, kind: str, stem: str, dest: Path) -> bool:
        """Ohne Bildliste: die naheliegenden Namen direkt probieren."""
        names: list[str] = []
        for v in _variants(stem) + _variants(strip_number_prefix(stem)):
            if thumb_name(v) not in names:
                names.append(thumb_name(v))
        for name in names:
            if await self._download(client, repo, kind, name, dest):
                return True
        return False
