"""Einstellungen: JSON-Datei mit Defaults, tief gemergt."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

from .plat import WINDOWS, default_data_dir, default_run_dir, root_dir
from .systems import SYSTEMS

DATA_DIR = Path(os.environ.get("RETROHUB_DATA") or default_data_dir())
SETTINGS_FILE = Path(os.environ.get("RETROHUB_SETTINGS", DATA_DIR / "settings.json"))
RUN_DIR = Path(os.environ.get("RETROHUB_RUN") or default_run_dir(DATA_DIR))
ROOT_DIR = root_dir()
APP_DIR = Path(os.environ.get("RETROHUB_APP", Path(__file__).resolve().parent.parent))
WEB_DIR = Path(os.environ.get("RETROHUB_WEB", APP_DIR.parent / "web"))

DEFAULTS: dict[str, Any] = {
    "general": {
        "server_name": "RetroHub",
        # Nach Spielende zurück in den Launcher (im Stream) statt Stream beenden
        "return_to_launcher": False,
        "moonlight_pc_name": "RetroHub",
        "moonlight_app_name": "RetroHub",
        # Pro Konsole eine eigene App in Moonlight (praktisch für Clients ohne RetroHub-App)
        "per_system_apps": True,
        "launcher_url": "http://127.0.0.1:8787/couch/?mode=stream",
    },
    "paths": {
        "roms": str(ROOT_DIR / "roms"),
        "bios": str(ROOT_DIR / "bios"),
        "saves": str(ROOT_DIR / "saves"),
        "cores": str(DATA_DIR / "cores"),
        # Optional: vorhandene ES-DE/EmuDeck-Medien und Gamelists weiterverwenden
        "esde_media": "",
        "esde_gamelists": "",
    },
    "stream": {
        "width": 1920,
        "height": 1080,
        "fps": 60,
        # Linux: vaapi | software. Windows: Sunshine wählt den Encoder der Grafikkarte selbst.
        "encoder": "auto" if WINDOWS else "vaapi",
        "max_bitrate_mbps": 0,       # 0 = Client entscheidet
        "hevc": True,
        "render_device": "" if WINDOWS else "/dev/dri/renderD128",
        # RetroHub-App im Heimnetz ohne PIN-Eingabe mit Sunshine koppeln
        "auto_pair": True,
    },
    "retroarch": {
        "video_driver": "vulkan",    # vulkan | glcore (Windows zusätzlich d3d11)
        "runahead": True,
        "runahead_frames": 1,
        "shader": "none",            # none | crt | lcd | sharp
        "integer_scale": False,
        "aspect": "core",            # core | 4:3 | 16:9 | full
        "smooth": False,
        "show_fps": False,
        "rewind": False,
        "audio_latency": 64,
        "hotkey_enable": "select",   # select | guide
        "autosave_state": True,
    },
    # runahead: "auto" = Vorgabe aus „retroarch“, sonst 0 (aus) bis 3 Bilder für diese Konsole
    "systems": {s.id: {"enabled": True, "core": s.default_core, "runahead": "auto"} for s in SYSTEMS},
    "input": {
        # Standard-Totzone für Controller ohne eigenes Profil
        "deadzone": 0.12,
        "nav_from_controllers": True,
        # Bluetooth-Adresse -> fester Spieler-Slot (1..4)
        "fixed_slots": {},
    },
    "sunshine": {
        "url": "https://127.0.0.1:47990",
        "user": "admin",
        "password": "",
    },
    # Home Assistant über MQTT (Discovery): Status, Spiel, Akkus, Tasten
    "homeassistant": {
        "enabled": False,
        "host": "",
        "port": 1883,
        "user": "",
        "password": "",
        "discovery_prefix": "homeassistant",
        "base_topic": "retrohub",
        # Ereignis „Akku-Warnung“ ab diesem Füllstand (0 = aus) – auch beim Einschalten
        "battery_alert": 10,
    },
    # Controller einschalten weckt den Fire TV (per ADB, der Fernseher folgt über HDMI-CEC)
    "wake": {
        "enabled": False,
        "firetv_host": "",
        "open_app": True,
    },
}

SECRET_FIELDS = (("sunshine", "password"), ("homeassistant", "password"))


REPLACE_KEYS = (("input", "fixed_slots"),)


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Settings:
    """Thread-sichere Einstellungen mit Persistenz."""

    def __init__(self, path: Path = SETTINGS_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    stored = json.loads(self.path.read_text("utf-8"))
                except (OSError, json.JSONDecodeError):
                    stored = {}
                self._data = _deep_merge(DEFAULTS, stored)
            # Sunshine-Zugang kann auch aus der Umgebung kommen (vom Installer gesetzt)
            if os.environ.get("SUNSHINE_PASSWORD"):
                self._data["sunshine"]["password"] = os.environ["SUNSHINE_PASSWORD"]
            if os.environ.get("SUNSHINE_USER"):
                self._data["sunshine"]["user"] = os.environ["SUNSHINE_USER"]

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), "utf-8")
            os.chmod(tmp, 0o600)  # enthält das Sunshine-Passwort
            tmp.replace(self.path)

    @property
    def data(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def section(self, name: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._data.get(name, {}))

    def get(self, section: str, key: str, default: Any = None) -> Any:
        with self._lock:
            return copy.deepcopy(self._data.get(section, {}).get(key, default))

    def update(self, patch: dict) -> dict:
        """Teil-Update (tief gemergt). Unbekannte Top-Level-Abschnitte werden ignoriert."""
        with self._lock:
            clean = {k: v for k, v in patch.items() if k in DEFAULTS}
            # Platzhalter aus dem Frontend nie als Passwort speichern
            for section, key in SECRET_FIELDS:
                if isinstance(clean.get(section), dict) and clean[section].get(key) == "********":
                    clean[section] = {k: v for k, v in clean[section].items() if k != key}
            self._data = _deep_merge(self._data, clean)
            # Diese Werte werden komplett ersetzt statt gemergt (damit Einträge löschbar sind)
            for section, key in REPLACE_KEYS:
                if key in clean.get(section, {}):
                    self._data[section][key] = copy.deepcopy(clean[section][key])
            self.save()
            return copy.deepcopy(self._data)

    def public(self) -> dict:
        """Für das Web-Frontend: ohne Passwort."""
        d = self.data
        for section, key in SECRET_FIELDS:
            if d.get(section, {}).get(key):
                d[section][key] = "********"
        return d
