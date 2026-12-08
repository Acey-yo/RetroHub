"""Arcade-ROMs heißen nur kurz (sf2.zip) – hier steht, welches Spiel dahintersteckt."""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

_FILE = Path(__file__).parent / "data" / "arcade_names.json.gz"


@lru_cache(maxsize=1)
def _names() -> dict[str, str]:
    try:
        with gzip.open(_FILE, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def full_name(stem: str) -> str | None:
    """'sf2' -> 'Street Fighter II: The World Warrior (World 910522)'; None, wenn unbekannt."""
    return _names().get(stem.lower())
