"""Cover & Screenshots: vorhandene ES-DE-Medien nutzen, sonst libretro-thumbnails laden."""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from .config import DATA_DIR
from .systems import BY_ID

log = logging.getLogger("retrohub.covers")

COVER_DIR = DATA_DIR / "covers"
SNAP_DIR = DATA_DIR / "snaps"
UPLOAD_DIR = DATA_DIR / "uploads"
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
THUMBS_BASE = "https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/{kind}/{name}.png"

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


class Covers:
    def __init__(self, settings, library):
        self.settings = settings
        self.library = library
        for d in (COVER_DIR, SNAP_DIR, UPLOAD_DIR):
            d.mkdir(parents=True, exist_ok=True)
        self.fetching = False
        self.progress = {"done": 0, "total": 0, "found": 0}

    def _esde_lookup(self, game: dict, kinds: tuple[str, ...]) -> Path | None:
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
                    if p.is_file():
                        return p
        # klassisches EmulationStation: images/<stem>-image.png
        for ext in IMG_EXT:
            p = rom_folder / "images" / f"{Path(rel).stem}-image{ext}"
            if p.is_file():
                return p
        return None

    def cover_path(self, game: dict) -> Path | None:
        if game.get("cover") and Path(game["cover"]).is_file():
            return Path(game["cover"])
        p = self._esde_lookup(game, ESDE_COVER_KINDS)
        if p:
            return p
        cached = COVER_DIR / f"{game['id']}.png"
        return cached if cached.is_file() else None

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
            sem = asyncio.Semaphore(4)
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                async def one(g: dict) -> None:
                    async with sem:
                        repo = BY_ID[g["system"]].thumbs
                        stem = Path(g["rel"]).stem
                        found = False
                        if self.cover_path(g) is None:
                            found = await self._try(client, repo, "Named_Boxarts", stem, COVER_DIR / f"{g['id']}.png")
                        if include_snaps and self.snap_path(g) is None:
                            await self._try(client, repo, "Named_Snaps", stem, SNAP_DIR / f"{g['id']}.png")
                        self.progress["done"] += 1
                        if found:
                            self.progress["found"] += 1
                await asyncio.gather(*(one(g) for g in todo))
            return self.progress
        finally:
            self.fetching = False

    async def _try(self, client: httpx.AsyncClient, repo: str, kind: str, stem: str, dest: Path) -> bool:
        for name in _variants(stem):
            url = THUMBS_BASE.format(repo=repo, kind=kind, name=quote(thumb_name(name)))
            try:
                r = await client.get(url)
            except httpx.HTTPError as exc:
                log.debug("Cover-Fehler %s: %s", url, exc)
                continue
            if r.status_code == 200 and r.content[:4] == b"\x89PNG":
                dest.write_bytes(r.content)
                return True
        return False
