"""Controller-Verwaltung: alle je gekoppelten Controller mit Namen, Akku und Profil.

Die ESP32-Empfänger kennen nur Bluetooth-Adressen. Hier merkt sich RetroHub dazu, welches
Modell es war, wie er heißt und wie er eingestellt ist (Tastenbelegung, Totzone, Empfindlichkeit,
Trigger-Schwelle, Vibration). Gespeichert in data/controllers.json.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("retrohub.controllers")

BUTTONS = ("a", "b", "x", "y", "l1", "r1", "l2", "r2", "l3", "r3", "select", "start")
ADDR_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
LIMITS = {"deadzone": (0.0, 0.5), "sensitivity": (0.5, 2.0), "trigger": (0.0, 0.8)}


def norm_addr(addr: str) -> str | None:
    a = (addr or "").strip().lower().replace("-", ":")
    return a if ADDR_RE.match(a) and a != "00:00:00:00:00:00" else None


def battery_percent(raw: int | None) -> int | None:
    """Bluepad32: 0 = unbekannt, 1 = leer … 255 = voll."""
    if not raw:
        return None
    return max(0, min(100, round((int(raw) - 1) * 100 / 250)))


# Stromversorgung laut Firmware (ab 1.5): 1 Akku, 2 lädt, 3 voll am Kabel
CHARGE = {1: "battery", 2: "charging", 3: "full"}


def default_profile(deadzone: float) -> dict:
    return {"remap": {}, "deadzone": round(float(deadzone), 2), "sensitivity": 1.0, "trigger": 0.0, "rumble": 100}


def clean_profile(raw: dict, base: dict) -> dict:
    """Profil aus dem Frontend prüfen; fehlende Werte aus base."""
    out = copy.deepcopy(base)
    if not isinstance(raw, dict):
        return out
    if isinstance(raw.get("remap"), dict):
        out["remap"] = {k: v for k, v in raw["remap"].items() if k in BUTTONS and v in BUTTONS and k != v}
    for key, (lo, hi) in LIMITS.items():
        if key in raw:
            try:
                out[key] = round(max(lo, min(hi, float(raw[key]))), 2)
            except (TypeError, ValueError):
                pass
    if "rumble" in raw:
        try:
            out["rumble"] = int(max(0, min(100, int(raw["rumble"]))))
        except (TypeError, ValueError):
            pass
    return out


class ControllerRegistry:
    def __init__(self, path: Path, settings):
        self.path = path
        self.settings = settings
        self._lock = threading.RLock()
        self._data: dict[str, dict] = {}
        self._live: dict[str, dict] = {}      # Adresse -> verbunden: Modell, Akku, Spieler, Empfänger
        self._known_by: dict[str, set[str]] = {}  # Adresse -> ESP32-Namen, auf denen er gekoppelt ist
        self._dirty_since: float | None = None
        self._removed: dict[str, float] = {}      # gerade entfernt -> kurz ignorieren, bis der ESP32 nachzieht
        self.load()

    # ---------- Persistenz ----------
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            self._data = {a: v for a, v in raw.get("controllers", {}).items() if norm_addr(a) and isinstance(v, dict)}
        except (OSError, json.JSONDecodeError, AttributeError):
            self._data = {}

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"controllers": self._data}, indent=2, ensure_ascii=False), "utf-8")
            tmp.replace(self.path)
            self._dirty_since = None

    def _touch(self) -> None:
        if self._dirty_since is None:
            self._dirty_since = time.time()

    # ---------- Status vom Input-Daemon ----------
    def observe(self, status: dict) -> list[dict]:
        """Status übernehmen. Rückgabe: neu aufgetauchte Controller (für eine Meldung in der Oberfläche)."""
        new: list[dict] = []
        live: dict[str, dict] = {}
        known_by: dict[str, set[str]] = {}
        changed = False
        now = time.time()
        with self._lock:
            self._removed = {a: t for a, t in self._removed.items() if now - t < 15}
            for esp in status.get("esp32", []):
                for addr in esp.get("known") or []:
                    a = norm_addr(addr)
                    if a and a not in self._removed:
                        known_by.setdefault(a, set()).add(esp.get("name") or "ESP32")
                if not esp.get("online"):
                    continue
                for c in esp.get("controllers", []):
                    a = norm_addr(c.get("bt_addr", ""))
                    if not a or a in self._removed:
                        continue
                    charge = CHARGE.get(c.get("power") or 0)
                    battery = battery_percent(c.get("battery"))
                    if charge == "full":
                        battery = 100
                    live[a] = {"model": c.get("model") or "", "battery": battery, "charge": charge,
                               "pad": c.get("pad"), "esp": esp.get("name") or "ESP32", "esp_id": esp.get("id")}
                    known_by.setdefault(a, set()).add(esp.get("name") or "ESP32")
                    entry = self._data.get(a)
                    if entry is None:
                        entry = self._data[a] = {"model": c.get("model") or "", "first_seen": now}
                        new.append({"bt_addr": a, "model": entry["model"]})
                        changed = True
                    elif c.get("model") and entry.get("model") != c.get("model"):
                        entry["model"] = c.get("model")
                        changed = True
                    if charge and not entry.get("has_charge"):   # meldet, ob er lädt
                        entry["has_charge"] = True
                        changed = True
                    entry["last_seen"] = now
            # nur auf dem Empfänger bekannt (vor dieser Version gekoppelt): ebenfalls aufnehmen
            for a in known_by:
                if a not in self._data:
                    self._data[a] = {"model": "", "first_seen": now}
                    changed = True
            self._live, self._known_by = live, known_by
            if changed:
                self.save()
            elif live:
                self._touch()
                if time.time() - (self._dirty_since or now) > 600:  # "zuletzt gesehen" alle 10 min sichern
                    self.save()
        return new

    # ---------- Abfragen ----------
    def deadzone_default(self) -> float:
        try:
            return float(self.settings.get("input", "deadzone", 0.12))
        except (TypeError, ValueError):
            return 0.12

    def profile(self, addr: str) -> dict:
        base = default_profile(self.deadzone_default())
        with self._lock:
            return clean_profile(self._data.get(addr, {}).get("profile") or {}, base)

    def profiles(self) -> dict[str, dict]:
        """Wirksame Profile aller bekannten Controller für den Input-Daemon."""
        with self._lock:
            return {a: self.profile(a) for a in self._data}

    def get(self, addr: str) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._data.get(addr))

    def list(self) -> list[dict]:
        fixed = self.settings.get("input", "fixed_slots", {}) or {}
        out = []
        with self._lock:
            for a, entry in self._data.items():
                live = self._live.get(a)
                model = (live or {}).get("model") or entry.get("model") or "Controller"
                out.append({
                    "bt_addr": a,
                    "name": entry.get("name") or model,
                    "custom_name": bool(entry.get("name")),
                    "model": model,
                    "connected": live is not None,
                    "battery": live.get("battery") if live else None,
                    "charge": live.get("charge") if live else None,
                    "has_charge": bool(entry.get("has_charge")),
                    "pad": live.get("pad") if live else None,
                    "receiver": live.get("esp") if live else ", ".join(sorted(self._known_by.get(a, []))) or None,
                    "paired": a in self._known_by,
                    "last_seen": entry.get("last_seen"),
                    "slot": fixed.get(a),
                    "profile": self.profile(a),
                    "custom_profile": bool(entry.get("profile")),
                })
        out.sort(key=lambda c: (not c["connected"], c["pad"] or 9, -(c["last_seen"] or 0)))
        return out

    # ---------- Ändern ----------
    def update(self, addr: str, name: str | None = None, profile: dict | None = None,
               reset_profile: bool = False) -> dict:
        with self._lock:
            entry = self._data.setdefault(addr, {"model": "", "first_seen": time.time()})
            if name is not None:
                name = name.strip()[:40]
                if name:
                    entry["name"] = name
                else:
                    entry.pop("name", None)
            if reset_profile:
                entry.pop("profile", None)
            elif profile is not None:
                cleaned = clean_profile(profile, self.profile(addr))
                if cleaned == default_profile(self.deadzone_default()):
                    entry.pop("profile", None)
                else:
                    entry["profile"] = cleaned
            self.save()
            return copy.deepcopy(entry)

    def remove(self, addr: str) -> bool:
        with self._lock:
            had = self._data.pop(addr, None) is not None
            self._removed[addr] = time.time()
            self._live.pop(addr, None)
            self._known_by.pop(addr, None)
            self.save()
            return had


def registry_path(data_dir: Path) -> Path:
    return Path(os.environ.get("RETROHUB_CONTROLLERS", data_dir / "controllers.json"))


class PairingWindow:
    """Kopplungsfenster wie bei Zigbee2MQTT: neue Controller nur, solange es offen ist."""

    MIN_S, MAX_S, DEFAULT_S = 30, 300, 120

    def __init__(self, inputlink, events):
        self.inputlink = inputlink
        self.events = events
        self.until = 0.0
        self.seconds = 0
        self._task: asyncio.Task | None = None

    def left(self) -> int:
        return max(0, int(round(self.until - time.time())))

    def snapshot(self) -> dict:
        left = self.left()
        return {"open": left > 0, "left": left, "seconds": self.seconds if left else 0}

    async def open(self, seconds: int | None = None) -> dict:
        s = int(max(self.MIN_S, min(self.MAX_S, seconds or self.DEFAULT_S)))
        self.until, self.seconds = time.time() + s, s
        await self.inputlink.set_allow_new(True)
        if self._task:
            self._task.cancel()
        self._task = asyncio.create_task(self._auto_close(s))
        log.info("Kopplungsfenster für %d s geöffnet", s)
        self.events.publish({"type": "pairing", **self.snapshot()})
        return self.snapshot()

    async def _auto_close(self, s: int) -> None:
        await asyncio.sleep(s)
        self._task = None
        await self.close()

    async def close(self) -> dict:
        was_open = self.until > 0
        self.until, self.seconds = 0.0, 0
        if self._task and self._task is not asyncio.current_task():
            self._task.cancel()
        self._task = None
        await self.inputlink.set_allow_new(False)
        if was_open:
            log.info("Kopplungsfenster geschlossen")
            self.events.publish({"type": "pairing", **self.snapshot()})
        return self.snapshot()
