"""Anbindung an Sunshine (Streaming-Motor).

* Pairing, Client-Liste, Status: über die Sunshine-Web-API (Basic Auth).
* Konfiguration und App-Liste:
  - Linux: RetroHub schreibt sunshine.conf/apps.json direkt (wir besitzen den Container)
    und startet Sunshine neu, wenn kein Stream läuft.
  - Windows: Sunshine liegt unter „Programme“ (nur für Administratoren beschreibbar). Dort geht
    alles über die Web-API: Apps einzeln speichern/löschen, Einstellungen zusammenführen, Neustart.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path

import httpx

from . import plat
from .artwork import render_tile
from .config import APP_DIR, DATA_DIR
from .systems import BY_ID

log = logging.getLogger("retrohub.sunshine")

if plat.WINDOWS:
    _SUNSHINE_DEFAULT = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Sunshine" / "config"
else:
    _SUNSHINE_DEFAULT = Path.home() / ".config" / "sunshine"
SUNSHINE_DIR = Path(os.environ.get("SUNSHINE_CONFIG_DIR") or _SUNSHINE_DEFAULT)
CONF_FILE = SUNSHINE_DIR / "sunshine.conf"
APPS_FILE = SUNSHINE_DIR / "apps.json"
ART_DIR = DATA_DIR / "artwork"
MANAGED_KEY = "retrohub-managed"
# Windows: Sunshine-Einstellungen über die API (Dateien sind dort schreibgeschützt)
USE_API = plat.WINDOWS and os.environ.get("RETROHUB_SUNSHINE_FILES") != "1"
# Felder, die GET /api/config zusätzlich zu den Einstellungen liefert
_CONFIG_META = ("status", "platform", "version")


def _session_bin() -> str:
    """Befehl, den Sunshine für die App „RetroHub“ startet (lebt so lange wie der Stream)."""
    env = os.environ.get("RETROHUB_SESSION_BIN")
    if env:
        return env
    script = APP_DIR / "bin" / "retrohub-session"
    if plat.WINDOWS:
        return f'"{plat.python_gui()}" "{script}"'
    return "/opt/retrohub/server/bin/retrohub-session"


SESSION_BIN = _session_bin()


class SunshineError(RuntimeError):
    pass


class Sunshine:
    def __init__(self, settings):
        self.settings = settings
        self.restart_pending = False

    # ---------- HTTP-API ----------
    def _client(self) -> httpx.AsyncClient:
        s = self.settings.section("sunshine")
        return httpx.AsyncClient(base_url=s["url"], auth=(s["user"], s["password"]), verify=False, timeout=8)

    async def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            async with self._client() as c:
                r = await c.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise SunshineError(f"Sunshine nicht erreichbar: {exc}") from exc
        if r.status_code == 401:
            raise SunshineError("Sunshine-Zugangsdaten falsch")
        if r.status_code >= 400:
            raise SunshineError(f"Sunshine-Fehler {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except json.JSONDecodeError:
            return {}

    async def status(self) -> dict:
        try:
            cfg = await self._call("GET", "/api/config")
            clients = await self._call("GET", "/api/clients/list")
            return {"online": True, "version": cfg.get("version"), "platform": cfg.get("platform"),
                    "clients": clients.get("named_certs", clients.get("clients", [])),
                    "restart_pending": self.restart_pending}
        except SunshineError as exc:
            return {"online": False, "error": str(exc), "restart_pending": self.restart_pending}

    async def pair(self, pin: str, name: str) -> bool:
        if not re.fullmatch(r"\d{4}", pin):
            raise SunshineError("Die PIN muss 4 Ziffern haben")
        # Neuere Sunshine-Versionen führen offene Pairing-Anfragen mit ID
        pending = []
        try:
            data = await self._call("GET", "/api/pin")
            pending = data.get("pending", data.get("pairings", [])) if isinstance(data, dict) else []
        except SunshineError:
            pending = []
        if pending:
            pid = pending[0].get("pairing_id") or pending[0].get("id")
            res = await self._call("POST", "/api/pin", {"pairing_id": pid, "pin": pin, "name": name})
        else:
            res = await self._call("POST", "/api/pin", {"pin": pin, "name": name})
        return bool(res.get("status"))

    async def unpair(self, uuid: str) -> bool:
        res = await self._call("POST", "/api/clients/unpair", {"uuid": uuid})
        return bool(res.get("status"))

    async def close_app(self) -> None:
        try:
            await self._call("POST", "/api/apps/close")
        except SunshineError as exc:
            log.warning("App schließen fehlgeschlagen: %s", exc)

    # ---------- Dateien ----------
    def write_config(self) -> bool:
        """Eigene Schlüssel in sunshine.conf setzen, fremde unverändert lassen. True = geändert."""
        ours = self._our_config()
        existing: dict[str, str] = {}
        if CONF_FILE.exists():
            for line in CONF_FILE.read_text("utf-8").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    existing[k.strip()] = v.strip()
        merged = dict(existing, **ours)
        if merged == existing:
            return False
        SUNSHINE_DIR.mkdir(parents=True, exist_ok=True)
        CONF_FILE.write_text("".join(f"{k} = {v}\n" for k, v in merged.items()), "utf-8")
        return True

    def _our_config(self) -> dict[str, str]:
        st = self.settings.section("stream")
        general = self.settings.section("general")
        ours = {
            "sunshine_name": general["moonlight_pc_name"],
            "origin_web_ui_allowed": "lan",
            "hevc_mode": "0" if st.get("hevc", True) else "1",
            "max_bitrate": str(int(st.get("max_bitrate_mbps", 0)) * 1000),
            "gamepad": "x360",
            "controller": "enabled",
            "min_log_level": "info",
        }
        if plat.WINDOWS:
            # Bildschirm und Encoder (NVENC/AMF/Quick Sync) erkennt Sunshine unter Windows selbst
            if st.get("encoder") == "software":
                ours["encoder"] = "software"
        else:
            ours.update({"capture": "wlr", "encoder": "software" if st["encoder"] == "software" else "vaapi",
                         "adapter_name": st["render_device"]})
        return ours

    def build_apps(self, systems_with_games: list[dict]) -> list[dict]:
        general = self.settings.section("general")
        ART_DIR.mkdir(parents=True, exist_ok=True)
        apps = []
        main_img = ART_DIR / "retrohub.png"
        render_tile(main_img, "RetroHub", "Alle Konsolen", ("#ff5a36", "#2a0e4a"))
        apps.append(self._app(general["moonlight_app_name"], SESSION_BIN, main_img))
        if general.get("per_system_apps", True):
            for s in systems_with_games:
                if not s["enabled"] or not s["games"]:
                    continue
                sysdef = BY_ID[s["id"]]
                img = ART_DIR / f"{s['id']}.png"
                render_tile(img, sysdef.short, sysdef.name, sysdef.colors, f"{s['games']} Spiele")
                apps.append(self._app(sysdef.name, f"{SESSION_BIN} --system {s['id']}", img))
        return apps

    @staticmethod
    def _app(name: str, cmd: str, image: Path) -> dict:
        return {
            "name": name,
            "cmd": cmd,
            "image-path": str(image),
            # false: endet das Startskript, endet auch der Stream (kein schwarzer Desktop)
            "auto-detach": "false",
            "wait-all": "true",
            "exit-timeout": "5",
            "prep-cmd": [{"do": "", "undo": f"{SESSION_BIN} --stop"}],
            MANAGED_KEY: True,
        }

    def write_apps(self, systems_with_games: list[dict]) -> bool:
        current = {"env": {}, "apps": []}
        if APPS_FILE.exists():
            try:
                current = json.loads(APPS_FILE.read_text("utf-8"))
            except json.JSONDecodeError:
                pass
        foreign = [a for a in current.get("apps", []) if not a.get(MANAGED_KEY) and not self._drop_foreign(a)]
        new = {"env": current.get("env", {}), "apps": self.build_apps(systems_with_games) + foreign}
        if new == current:
            return False
        SUNSHINE_DIR.mkdir(parents=True, exist_ok=True)
        APPS_FILE.write_text(json.dumps(new, indent=4, ensure_ascii=False), "utf-8")
        return True

    @staticmethod
    def _drop_foreign(app: dict) -> bool:
        # Im Container zeigt „Desktop“ nur eine schwarze Sway-Fläche. Unter Windows ist es der
        # echte Desktop – den (und Steam usw.) lassen wir stehen.
        return not plat.WINDOWS and app.get("name") == "Desktop"

    # ---------- Windows: über die Web-API ----------
    async def _apply_via_api(self, systems_with_games: list[dict]) -> tuple[bool, bool]:
        """Liefert (Einstellungen geändert, Apps geändert)."""
        config_changed = apps_changed = False
        # Einstellungen: Sunshine ersetzt die ganze Datei – also vorhandene Werte mitschicken
        cfg = await self._call("GET", "/api/config")
        current = {k: str(v) for k, v in cfg.items() if k not in _CONFIG_META and v is not None}
        merged = dict(current, **self._our_config())
        if merged != current:
            await self._call("POST", "/api/config", merged)
            config_changed = True
        # Apps: eigene löschen (von hinten, Indizes verschieben sich) und neu anlegen
        data = await self._call("GET", "/api/apps")
        apps = data.get("apps", [])
        wanted = self.build_apps(systems_with_games)
        ours = [a for a in apps if a.get(MANAGED_KEY)]
        if _comparable(ours) != _comparable(wanted):
            for i in reversed(range(len(apps))):
                if apps[i].get(MANAGED_KEY):
                    await self._call("DELETE", f"/api/apps/{i}")
            for app in wanted:
                await self._call("POST", "/api/apps", {**app, "index": -1})
            apps_changed = True
        return config_changed, apps_changed

    async def apply(self, systems_with_games: list[dict], stream_active: bool) -> dict:
        if USE_API:
            try:
                config_changed, apps_changed = await self._apply_via_api(systems_with_games)
            except SunshineError as exc:
                log.warning("Sunshine-Einstellungen nicht übernommen: %s", exc)
                return {"changed": False, "restart_pending": self.restart_pending, "error": str(exc)}
            changed = config_changed or apps_changed
            # Apps übernimmt Sunshine sofort; die Einstellungen erst nach einem Neustart
            if config_changed:
                if stream_active:
                    self.restart_pending = True
                else:
                    await self.restart()
            return {"changed": changed, "restart_pending": self.restart_pending}
        changed = self.write_config() | self.write_apps(systems_with_games)
        if changed:
            if stream_active:
                self.restart_pending = True
            else:
                await self.restart()
        return {"changed": changed, "restart_pending": self.restart_pending}

    async def restart(self) -> None:
        self.restart_pending = False
        if os.environ.get("RETROHUB_FAKE_PROCS") == "1":
            return
        if plat.WINDOWS:
            # Sunshine beendet sich; der Windows-Dienst startet es gleich wieder
            try:
                await self._call("POST", "/api/restart")
            except SunshineError:
                pass  # die Verbindung reißt beim Neustart ab – das ist hier normal
            return
        proc = await asyncio.create_subprocess_exec("systemctl", "--user", "restart", "retrohub-sunshine.service")
        await proc.wait()


def _comparable(apps: list[dict]) -> list[dict]:
    """Apps vergleichbar machen (Sunshine ergänzt beim Speichern eigene Felder und sortiert)."""
    keys = ("name", "cmd", "image-path", "prep-cmd")
    return sorted(({k: a.get(k) for k in keys} for a in apps), key=lambda a: a["name"] or "")
