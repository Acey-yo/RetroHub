"""RetroArch-Konfiguration erzeugen und Startbefehl bauen."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from . import plat
from .config import APP_DIR, DATA_DIR
from .systems import BY_ID

RA_DIR = DATA_DIR / "retroarch"
BASE_CFG = RA_DIR / "retroarch.cfg"
LAUNCH_CFG = RA_DIR / "launch.cfg"
AUTOCONFIG_SRC = APP_DIR / "deploy" / "retroarch" / "autoconfig"
# Kernoptionen und Overrides je Kern (RetroArchs „config“-Ordner)
CORE_CFG_DIR = RA_DIR / "config"
CORE_DEFAULTS_MARK = RA_DIR / "core-defaults.json"

# RetroHub-Vorgaben für Kernoptionen: Schlüssel -> (unser Wert, Vorgabe des Kerns). Jede wird genau
# einmal gesetzt, und nur, wo noch die Vorgabe des Kerns steht. Was jemand danach im
# RetroArch-Menü ändert, bleibt.
CORE_DEFAULTS = {
    "SwanStation": {
        # dreifache Auflösung: deutlich schärfer auf dem Fernseher, auf dem t740 noch flüssig
        "swanstation_GPU_ResolutionScale": ("3", "1"),
        # PGXP: weniger wackelnde Polygone und verzerrte Texturen (Culling und Texturen folgen)
        "swanstation_GPU_PGXPEnable": ("true", "false"),
    },
}
_OPT_LINE = re.compile(r'^\s*([^=\s]+)\s*=\s*"(.*)"\s*$')

# Leichte Systeme, bei denen Run-Ahead praktisch gratis Latenz spart
RUNAHEAD_SYSTEMS = {"nes", "snes", "gb", "gbc", "gba", "mastersystem", "megadrive", "gamegear",
                    "pcengine", "atari2600", "arcade", "psx"}
HANDHELDS = {"gb", "gbc", "gba", "gamegear", "nds", "psp"}

# Joypad-Indizes für udev bei xpad-kompatiblen Pads (RetroHub Pad, Sunshine X360)
BTN_UDEV = {"a": 0, "b": 1, "x": 2, "y": 3, "l1": 4, "r1": 5, "select": 6, "start": 7, "guide": 8, "l3": 9, "r3": 10}
# Unter Windows (XInput, virtuelle Xbox-360-Pads über ViGEmBus): Start und Back sind vertauscht
BTN_XINPUT = {"a": 0, "b": 1, "x": 2, "y": 3, "l1": 4, "r1": 5, "start": 6, "select": 7, "l3": 8, "r3": 9, "guide": 10}
# Windows mit SDL2/SDL3 (Gamepad-API): Xbox-, PlayStation-, Switch-Pro- und 8BitDo-Controller am PC
# melden genau wie die virtuellen ESP32-Pads dieselbe Tastenbelegung (Steuerkreuz = Tasten 11–14)
BTN_SDL = {"a": 0, "b": 1, "x": 2, "y": 3, "select": 4, "guide": 5, "start": 6, "l3": 7, "r3": 8, "l1": 9, "r1": 10}
SDL_BINDS = {
    "b_btn": "0", "a_btn": "1", "y_btn": "2", "x_btn": "3", "select_btn": "4", "start_btn": "6",
    "l3_btn": "7", "r3_btn": "8", "l_btn": "9", "r_btn": "10",
    "up_btn": "11", "down_btn": "12", "left_btn": "13", "right_btn": "14",
    "l2_axis": "+4", "r2_axis": "+5",
    "l_x_plus_axis": "+0", "l_x_minus_axis": "-0", "l_y_plus_axis": "+1", "l_y_minus_axis": "-1",
    "r_x_plus_axis": "+2", "r_x_minus_axis": "-2", "r_y_plus_axis": "+3", "r_y_minus_axis": "-3",
}
BTN = BTN_XINPUT if plat.WINDOWS else BTN_UDEV
# Achsen der Schultertasten: LT = Zurückspulen, RT = Vorspulen
AXIS_LT, AXIS_RT = ("+4", "+5") if plat.WINDOWS else ("+2", "+5")


def joypad_driver() -> str:
    """Linux: udev. Windows: SDL, wenn RetroArch damit gebaut ist (SDL-DLL liegt bei), sonst XInput."""
    if not plat.WINDOWS:
        return "udev"
    exe = find_retroarch()
    if exe:
        folder = Path(exe).parent
        if plat.is_file(folder / "SDL3.dll"):
            return "sdl3"
        if plat.is_file(folder / "SDL2.dll"):
            return "sdl2"
    return "xinput"


def button_layout(driver: str) -> tuple[dict, str, str]:
    """Tastennummern für die Hotkeys und Achsen von LT/RT je nach Joypad-Treiber."""
    if driver in ("sdl2", "sdl3"):
        return BTN_SDL, "+4", "+5"
    if driver == "xinput":
        return BTN_XINPUT, "+4", "+5"
    return BTN_UDEV, "+2", "+5"

# Windows: Profil für die virtuellen Pads (XInput meldet sie als „XInput Controller“ 045E:028E)
XINPUT_PROFILE = {
    "input_driver": "xinput", "input_device": "XInput Controller", "input_device_display_name": "RetroHub Controller",
    "input_vendor_id": "1118", "input_product_id": "654",
    "input_b_btn": "0", "input_a_btn": "1", "input_y_btn": "2", "input_x_btn": "3",
    "input_l_btn": "4", "input_r_btn": "5", "input_start_btn": "6", "input_select_btn": "7",
    "input_l3_btn": "8", "input_r3_btn": "9", "input_menu_toggle_btn": "10",
    "input_up_btn": "h0up", "input_down_btn": "h0down", "input_left_btn": "h0left", "input_right_btn": "h0right",
    "input_l2_axis": "+4", "input_r2_axis": "+5",
    "input_l_x_plus_axis": "+0", "input_l_x_minus_axis": "-0", "input_l_y_plus_axis": "-1", "input_l_y_minus_axis": "+1",
    "input_r_x_plus_axis": "+2", "input_r_x_minus_axis": "-2", "input_r_y_plus_axis": "-3", "input_r_y_minus_axis": "+3",
}

SHADERS = {
    "crt": "shaders_slang/crt/crt-geom.slangp",
    "lcd": "shaders_slang/handheld/lcd-grid-v2.slangp",
    "sharp": "shaders_slang/interpolation/sharp-bilinear-simple.slangp",
}

ASPECT_INDEX = {"4:3": 0, "16:9": 1, "full": 24}


def _q(v) -> str:
    if isinstance(v, bool):
        v = "true" if v else "false"
    return f'"{v}"'


def _write_cfg(path: Path, values: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{k} = {_q(v)}\n" for k, v in values.items()), "utf-8")


def find_retroarch() -> str | None:
    return plat.find_retroarch(DATA_DIR)


def core_path(settings, core_id: str) -> Path:
    return Path(settings.get("paths", "cores")) / f"{core_id}_libretro{plat.CORE_EXT}"


def installed_cores(settings) -> set[str]:
    d = Path(settings.get("paths", "cores"))
    suffix = f"_libretro{plat.CORE_EXT}"
    if not d.is_dir():
        return set()
    return {p.name[: -len(suffix)] for p in d.glob(f"*{suffix}")}


def resource_dir(name: str) -> Path:
    """Menügrafik, Shader, Core-Infos: von RetroHub geladen oder (Windows) bei RetroArch dabei."""
    ours = RA_DIR / name
    if ours.is_dir():
        return ours
    exe = find_retroarch()
    if exe:
        bundled = Path(exe).parent / name
        if bundled.is_dir():
            return bundled
    return ours


def _legacy_core_config_dir() -> Path:
    """Wo RetroArch Kernoptionen bisher abgelegt hat (Vorgabe ohne rgui_config_directory).
    Unter Windows gab es kein „bisher“ – der Ordner existiert dort einfach nicht."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "retroarch" / "config"


def _read_opt(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text("utf-8").splitlines():
            m = _OPT_LINE.match(line)
            if m:
                out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def apply_core_defaults() -> None:
    """RetroHub-Vorgaben in die .opt-Dateien der Kerne schreiben (siehe CORE_DEFAULTS)."""
    try:
        applied = json.loads(CORE_DEFAULTS_MARK.read_text("utf-8"))
    except (OSError, ValueError):
        applied = {}
    for lib, opts in CORE_DEFAULTS.items():
        path = CORE_CFG_DIR / lib / f"{lib}.opt"
        values = _read_opt(path)
        done = set(applied.get(lib, []))
        dirty = False
        for key, (ours, core_default) in opts.items():
            if key in done:
                continue
            if values.get(key, core_default) == core_default:
                values[key] = ours
                dirty = True
            done.add(key)
        if dirty:
            _write_cfg(path, values)
        applied[lib] = sorted(done)
    CORE_DEFAULTS_MARK.parent.mkdir(parents=True, exist_ok=True)
    CORE_DEFAULTS_MARK.write_text(json.dumps(applied, indent=1), "utf-8")


def _prepare_core_config() -> None:
    # Einmal umziehen: bisher lagen Kernoptionen im Home-Verzeichnis, jetzt bei RetroHub
    if not CORE_CFG_DIR.exists():
        old = _legacy_core_config_dir()
        if old.is_dir():
            try:
                shutil.copytree(old, CORE_CFG_DIR)
            except OSError:
                pass
        CORE_CFG_DIR.mkdir(parents=True, exist_ok=True)
    apply_core_defaults()


def write_base_config(settings) -> Path:
    """Globale retroarch.cfg aus den RetroHub-Einstellungen erzeugen (wird bei jedem Start erneuert)."""
    ra = settings.section("retroarch")
    paths = settings.section("paths")
    saves = Path(paths["saves"])
    autoconf = RA_DIR / "autoconfig"
    autoconf.mkdir(parents=True, exist_ok=True)
    joypad = joypad_driver()
    btn, axis_lt, axis_rt = button_layout(joypad)
    if joypad == "xinput":
        _write_cfg(autoconf / "RetroHub XInput.cfg", XINPUT_PROFILE)
        _write_cfg(autoconf / "xinput" / "RetroHub XInput.cfg", XINPUT_PROFILE)
    elif not plat.WINDOWS and AUTOCONFIG_SRC.is_dir():
        for f in AUTOCONFIG_SRC.glob("*.cfg"):
            shutil.copy2(f, autoconf / f.name)

    hk = btn["guide"] if ra.get("hotkey_enable") == "guide" else btn["select"]
    assets = resource_dir("assets")
    video = ra.get("video_driver")
    if video not in ("glcore", "d3d11") or (video == "d3d11" and not plat.WINDOWS):
        video = "vulkan"
    values = {
        # Video
        "video_driver": video,
        "video_fullscreen": True,
        "video_windowed_fullscreen": True,
        "video_vsync": True,
        # Niedrige Verzögerung: Doppelpuffer, Bild so spät wie möglich rechnen, Eingaben spät abfragen
        "video_max_swapchain_images": "2",
        "video_frame_delay": "0",
        "video_frame_delay_auto": True,
        "video_hard_sync": True,
        "video_hard_sync_frames": "0",
        "video_waitable_swapchains": True,
        "input_poll_type_behavior": "2",
        "video_smooth": ra.get("smooth", False),
        "video_scale_integer": ra.get("integer_scale", False),
        "video_font_size": "28",
        "fps_show": ra.get("show_fps", False),
        "video_shader_enable": ra.get("shader", "none") != "none",
        # Audio
        "audio_driver": "wasapi" if plat.WINDOWS else "pulse",
        "audio_latency": int(ra.get("audio_latency", 64)),
        # Eingabe
        "input_driver": "dinput" if plat.WINDOWS else "wayland",
        "input_joypad_driver": joypad,
        "joypad_autoconfig_dir": str(autoconf),
        # SDL: feste Belegung für alle Spieler (unten) statt Profilen je Controller
        "input_autodetect_enable": joypad not in ("sdl2", "sdl3"),
        "input_max_users": "4",
        "input_enable_hotkey_btn": str(hk),
        "input_exit_emulator_btn": str(btn["start"]),
        "input_menu_toggle_btn": str(btn["x"]),
        "input_save_state_btn": str(btn["r1"]),
        "input_load_state_btn": str(btn["l1"]),
        "input_hold_fast_forward_axis": axis_rt,
        "input_rewind_axis": axis_lt,
        "input_menu_toggle_gamepad_combo": "0",
        "quit_press_twice": True,
        "pause_nonactive": False,
        "ui_menubar_enable": False,   # Windows: keine Menüleiste im Fenster (Alt würde sie öffnen)
        # Menü / Oberfläche
        "menu_driver": "ozone" if (assets / "ozone").is_dir() else "rgui",
        "assets_directory": str(assets),
        "menu_show_core_updater": False,
        "menu_show_online_updater": False,
        "config_save_on_exit": False,
        "notification_show_autoconfig": False,
        "notification_show_remap_load": False,
        "notification_show_config_override_load": False,
        "user_language": "6",  # Deutsch
        # Pfade
        "system_directory": paths["bios"],
        "savefile_directory": str(saves / "saves"),
        "savestate_directory": str(saves / "states"),
        "screenshot_directory": str(saves / "screenshots"),
        "sort_savefiles_by_content_enable": True,
        "sort_savestates_by_content_enable": True,
        "libretro_directory": paths["cores"],
        "libretro_info_path": _info_path(),
        "video_shader_dir": str(resource_dir("shaders")),
        "cache_directory": str(RA_DIR / "cache"),
        # Spielstände
        "savestate_auto_save": ra.get("autosave_state", True),
        "savestate_auto_load": ra.get("autosave_state", True),
        "savestate_auto_index": True,
        "savestate_max_keep": "10",
        # Vorschaubild zu jedem Spielstand (fürs RetroHub-Menü im Spiel)
        "savestate_thumbnail_enable": True,
        "rewind_enable": ra.get("rewind", False),
        # Netzwerk-Befehle: RetroHub beendet Spiele darüber sauber (nur localhost)
        "network_cmd_enable": True,
        "network_cmd_port": "55355",
    }
    aspect = ra.get("aspect", "core")
    if aspect == "core":
        values["video_aspect_ratio_auto"] = True
    else:
        values["video_aspect_ratio_auto"] = False
        values["aspect_ratio_index"] = str(ASPECT_INDEX.get(aspect, 0))
    values["rgui_config_directory"] = str(CORE_CFG_DIR)
    if joypad in ("sdl2", "sdl3"):
        for n in range(1, 5):
            values.update({f"input_player{n}_{k}": v for k, v in SDL_BINDS.items()})
    if plat.WINDOWS:
        # Unter Windows schreibt RetroArch nichts auf die Konsole – eigenes Protokoll für die Fehlersuche
        log_dir = DATA_DIR / "logs" / "retroarch"
        log_dir.mkdir(parents=True, exist_ok=True)
        values.update({"log_to_file": True, "log_to_file_timestamp": False, "log_dir": str(log_dir),
                       "log_verbosity": True, "frontend_log_level": "1"})
    for d in ("saves", "states", "screenshots"):
        (saves / d).mkdir(parents=True, exist_ok=True)
    _prepare_core_config()
    _write_cfg(BASE_CFG, values)
    return BASE_CFG


def _info_path() -> str:
    if not plat.WINDOWS and Path("/usr/share/libretro/info").is_dir():
        return "/usr/share/libretro/info"
    return str(resource_dir("info"))


def shader_for(settings, system_id: str) -> Path | None:
    choice = settings.get("retroarch", "shader", "none")
    if choice == "none":
        return None
    if choice == "auto":
        choice = "lcd" if system_id in HANDHELDS else "crt"
    rel = SHADERS.get(choice)
    if not rel:
        return None
    p = resource_dir("shaders") / rel
    return p if p.is_file() else None


def runahead_for(settings, system_id: str) -> tuple[bool, int]:
    """Run-Ahead für eine Konsole: eigene Einstellung oder die allgemeine Vorgabe."""
    ra = settings.section("retroarch")
    per = settings.section("systems").get(system_id, {}).get("runahead", "auto")
    if per in (None, "", "auto"):
        frames = max(1, min(3, int(ra.get("runahead_frames", 1) or 1)))
        return bool(ra.get("runahead")) and system_id in RUNAHEAD_SYSTEMS, frames
    try:
        frames = max(0, min(3, int(per)))
    except (TypeError, ValueError):
        frames = 0
    return frames > 0, max(1, frames)


def build_command(settings, game: dict) -> tuple[list[str], str]:
    """Liefert (argv, core_id) für ein Spiel."""
    system = BY_ID[game["system"]]
    core = settings.section("systems").get(system.id, {}).get("core", system.default_core)
    exe = find_retroarch() or "retroarch"
    write_base_config(settings)
    ra = settings.section("retroarch")
    enabled, frames = runahead_for(settings, system.id)
    launch = {
        "run_ahead_enabled": enabled,
        "run_ahead_frames": str(frames),
        "run_ahead_secondary_instance": True,
        "run_ahead_hide_warnings": True,
    }
    _write_cfg(LAUNCH_CFG, launch)
    argv = [exe, "--fullscreen", "--config", str(BASE_CFG), "--appendconfig", str(LAUNCH_CFG),
            "-L", str(core_path(settings, core))]
    shader = shader_for(settings, system.id)
    if shader:
        argv += ["--set-shader", str(shader)]
    argv.append(game["path"])
    return argv, core
