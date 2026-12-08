"""Erzeugt retrohub/data/arcade_names.json.gz: Kurzname des Arcade-ROMs (sf2) -> vollständiger Titel.

Quelle: libretro-database (FBNeo, MAME 2003-Plus). Aufruf:
  python3 tools/gen_arcade_names.py <libretro-database> retrohub/data/arcade_names.json.gz
"""
import gzip
import json
import re
import sys
from pathlib import Path

GAME = re.compile(r'game\s*\(\s*name\s+"((?:[^"\\]|\\.)*)".*?\n\)', re.S)
ROM = re.compile(r'rom\s*\(\s*name\s+"?([^\s"]+?)\.zip"?\s')


def parse(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in GAME.finditer(path.read_text("utf-8", "replace")):
        r = ROM.search(m.group(0))
        if r:
            out.setdefault(r.group(1).lower(), m.group(1).replace('\\"', '"'))
    return out


def main() -> None:
    db, dest = Path(sys.argv[1]), Path(sys.argv[2])
    names: dict[str, str] = {}
    for rel in ("metadat/fbneo-split/FBNeo - Arcade Games.dat", "metadat/mame-nonmerged/MAME 2003-Plus.dat"):
        for k, v in parse(db / rel).items():
            names.setdefault(k, v)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(dest, "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump(dict(sorted(names.items())), fh, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(names)} Namen -> {dest} ({dest.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
