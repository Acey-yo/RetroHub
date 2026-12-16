"""Bekannte Konsolen/Systeme, ihre Dateiendungen, Cores und Cover-Quellen.

Ordnernamen folgen ES-DE/EmuDeck (z. B. ``psx``, ``genesis``), damit eine
bestehende EmuDeck-ROM-Sammlung ohne Umbenennen funktioniert.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Core:
    id: str            # Dateiname ohne _libretro.so
    name: str          # Anzeigename
    note: str = ""     # Hinweis fürs Web-Frontend


@dataclass(frozen=True)
class Bios:
    file: str
    required: bool
    note: str = ""


@dataclass(frozen=True)
class System:
    id: str
    name: str
    short: str
    maker: str
    year: int
    folders: tuple[str, ...]
    extensions: tuple[str, ...]
    cores: tuple[Core, ...]
    thumbs: str = ""                 # Repo-Name bei libretro-thumbnails
    colors: tuple[str, str] = ("#3a3f58", "#1b1e2b")
    bios: tuple[Bios, ...] = ()
    multi_disc: bool = False         # .m3u/.cue bevorzugen, .bin-Spuren ausblenden
    order: int = 100

    @property
    def default_core(self) -> str:
        return self.cores[0].id


ARCHIVES = (".zip", ".7z")

SYSTEMS: tuple[System, ...] = (
    System(
        id="nes", name="Nintendo Entertainment System", short="NES", maker="Nintendo", year=1983,
        folders=("nes", "famicom", "fds"), extensions=(".nes", ".fds", ".unf", ".unif") + ARCHIVES,
        cores=(Core("mesen", "Mesen", "sehr genau"), Core("fceumm", "FCEUmm"), Core("nestopia", "Nestopia UE")),
        thumbs="Nintendo_-_Nintendo_Entertainment_System", colors=("#c8323c", "#4a1016"), order=10,
    ),
    System(
        id="snes", name="Super Nintendo", short="SNES", maker="Nintendo", year=1990,
        folders=("snes", "sfc", "superfamicom"), extensions=(".sfc", ".smc", ".swc", ".fig", ".bs") + ARCHIVES,
        cores=(Core("snes9x", "Snes9x"), Core("bsnes", "bsnes", "sehr genau, braucht mehr CPU")),
        thumbs="Nintendo_-_Super_Nintendo_Entertainment_System", colors=("#7b5cc9", "#251a45"), order=20,
    ),
    System(
        id="n64", name="Nintendo 64", short="N64", maker="Nintendo", year=1996,
        folders=("n64",), extensions=(".n64", ".z64", ".v64") + ARCHIVES,
        cores=(Core("mupen64plus_next", "Mupen64Plus-Next", "GLideN64 / ParaLLEl-RDP"),
               Core("parallel_n64", "ParaLLEl N64")),
        thumbs="Nintendo_-_Nintendo_64", colors=("#1f8f4e", "#0b3320"), order=30,
    ),
    System(
        id="gb", name="Game Boy", short="GB", maker="Nintendo", year=1989,
        folders=("gb",), extensions=(".gb",) + ARCHIVES,
        cores=(Core("gambatte", "Gambatte"), Core("sameboy", "SameBoy"), Core("mgba", "mGBA")),
        thumbs="Nintendo_-_Game_Boy", colors=("#8fa31e", "#2f3608"), order=40,
    ),
    System(
        id="gbc", name="Game Boy Color", short="GBC", maker="Nintendo", year=1998,
        folders=("gbc",), extensions=(".gbc",) + ARCHIVES,
        cores=(Core("gambatte", "Gambatte"), Core("sameboy", "SameBoy"), Core("mgba", "mGBA")),
        thumbs="Nintendo_-_Game_Boy_Color", colors=("#d4447a", "#4a0f28"), order=41,
    ),
    System(
        id="gba", name="Game Boy Advance", short="GBA", maker="Nintendo", year=2001,
        folders=("gba",), extensions=(".gba",) + ARCHIVES,
        cores=(Core("mgba", "mGBA"),),
        thumbs="Nintendo_-_Game_Boy_Advance", colors=("#4b4fc4", "#15174a"), order=42,
        bios=(Bios("gba_bios.bin", False, "optional, verbessert Kompatibilität"),),
    ),
    System(
        id="nds", name="Nintendo DS", short="NDS", maker="Nintendo", year=2004,
        folders=("nds",), extensions=(".nds",) + ARCHIVES,
        cores=(Core("melondsds", "melonDS DS"), Core("desmume", "DeSmuME")),
        thumbs="Nintendo_-_Nintendo_DS", colors=("#9aa0a6", "#2a2d31"), order=45,
    ),
    System(
        id="psx", name="PlayStation", short="PS1", maker="Sony", year=1994,
        folders=("psx", "ps1", "playstation"), extensions=(".m3u", ".cue", ".chd", ".pbp", ".iso", ".img", ".ccd"),
        cores=(Core("pcsx_rearmed", "PCSX ReARMed", "läuft auch ohne BIOS"),
               Core("swanstation", "SwanStation", "3-fache Auflösung, braucht BIOS"),
               Core("mednafen_psx_hw", "Beetle PSX HW", "sehr genau, braucht BIOS")),
        thumbs="Sony_-_PlayStation", colors=("#5f6b7a", "#1c2129"), multi_disc=True, order=50,
        bios=(Bios("scph5501.bin", False, "USA – empfohlen"), Bios("scph5502.bin", False, "Europa"),
              Bios("scph5500.bin", False, "Japan")),
    ),
    System(
        id="psp", name="PlayStation Portable", short="PSP", maker="Sony", year=2004,
        folders=("psp",), extensions=(".iso", ".cso", ".pbp", ".chd"),
        cores=(Core("ppsspp", "PPSSPP"),),
        thumbs="Sony_-_PlayStation_Portable", colors=("#3d3d3d", "#0f0f0f"), order=55,
    ),
    System(
        id="mastersystem", name="Master System", short="SMS", maker="Sega", year=1985,
        folders=("mastersystem", "sms"), extensions=(".sms",) + ARCHIVES,
        cores=(Core("genesis_plus_gx", "Genesis Plus GX"),),
        thumbs="Sega_-_Master_System_-_Mark_III", colors=("#d83a2e", "#3f0f0b"), order=60,
    ),
    System(
        id="megadrive", name="Mega Drive", short="MD", maker="Sega", year=1988,
        folders=("megadrive", "genesis", "md"), extensions=(".md", ".gen", ".smd", ".bin") + ARCHIVES,
        cores=(Core("genesis_plus_gx", "Genesis Plus GX"), Core("picodrive", "PicoDrive")),
        thumbs="Sega_-_Mega_Drive_-_Genesis", colors=("#2a2a2a", "#7a0c0c"), order=61,
    ),
    System(
        id="gamegear", name="Game Gear", short="GG", maker="Sega", year=1990,
        folders=("gamegear", "gg"), extensions=(".gg",) + ARCHIVES,
        cores=(Core("genesis_plus_gx", "Genesis Plus GX"),),
        thumbs="Sega_-_Game_Gear", colors=("#2b4fa8", "#0c173a"), order=62,
    ),
    System(
        id="dreamcast", name="Dreamcast", short="DC", maker="Sega", year=1998,
        folders=("dreamcast", "dc"), extensions=(".chd", ".cdi", ".gdi", ".m3u"),
        cores=(Core("flycast", "Flycast"),),
        thumbs="Sega_-_Dreamcast", colors=("#e86a1c", "#4a1c04"), multi_disc=True, order=65,
        bios=(Bios("dc/dc_boot.bin", False, "optional, Flycast hat HLE-BIOS"),
              Bios("dc/dc_flash.bin", False, "optional")),
    ),
    System(
        id="pcengine", name="PC Engine", short="PCE", maker="NEC", year=1987,
        folders=("pcengine", "tg16", "turbografx16"), extensions=(".pce",) + ARCHIVES,
        cores=(Core("mednafen_pce_fast", "Beetle PCE Fast"),),
        thumbs="NEC_-_PC_Engine_-_TurboGrafx_16", colors=("#f0f0f0", "#8a8a8a"), order=70,
    ),
    System(
        id="atari2600", name="Atari 2600", short="2600", maker="Atari", year=1977,
        folders=("atari2600",), extensions=(".a26",) + ARCHIVES,
        cores=(Core("stella", "Stella"),),
        thumbs="Atari_-_2600", colors=("#a0522d", "#2e1608"), order=80,
    ),
    System(
        id="arcade", name="Arcade", short="ARC", maker="FinalBurn Neo", year=1980,
        folders=("arcade", "fbneo", "mame"), extensions=(".zip", ".7z"),
        cores=(Core("fbneo", "FinalBurn Neo"),),
        thumbs="FBNeo_-_Arcade_Games", colors=("#e0b400", "#3d2f00"), order=90,
    ),
)

BY_ID: dict[str, System] = {s.id: s for s in SYSTEMS}

# Ordnername -> System (erste Übereinstimmung gewinnt)
BY_FOLDER: dict[str, System] = {}
for _s in SYSTEMS:
    for _f in _s.folders:
        BY_FOLDER.setdefault(_f.lower(), _s)


def all_core_ids() -> list[str]:
    seen: list[str] = []
    for s in SYSTEMS:
        for c in s.cores:
            if c.id not in seen:
                seen.append(c.id)
    return seen
