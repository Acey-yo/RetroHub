"""Anbindung an Sunshine (Streaming-Motor).

* Pairing, Client-Liste, Status: über die Sunshine-Web-API (Basic Auth).
* Konfiguration und App-Liste: RetroHub schreibt sunshine.conf/apps.json direkt
  (wir besitzen den Container) und startet Sunshine neu, wenn kein Stream läuft.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path

import httpx

from .artwork import render_tile
from .config import DATA_DIR
from .systems import BY_ID

log = logging.getLogger("retrohub.sunshine")

SUNSHINE_DIR = Path(os.environ.get("SUNSHINE_CONFIG_DIR", Path.home() / ".config" / "sunshine"))
CONF_FILE = SUNSHINE_DIR / "sunshine.conf"
APPS_FILE = SUNSHINE_DIR / "apps.json"
ART_DIR = DATA_DIR / "artwork"
SESSION_BIN = os.environ.get("RETROHUB_SESSION_BIN", "/opt/retrohub/server/bin/retrohub-session")
MANAGED_KEY = "retrohub-managed"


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
        st = self.settings.section("stream")
        general = self.settings.section("general")
        ours = {
            "sunshine_name": general["moonlight_pc_name"],
            "capture": "wlr",
            "encoder": "software" if st["encoder"] == "software" else "vaapi",
            "adapter_name": st["render_device"],
            "origin_web_ui_allowed": "lan",
            "hevc_mode": "0" if st.get("hevc", True) else "1",
            "max_bitrate": str(int(st.get("max_bitrate_mbps", 0)) * 1000),
            "gamepad": "x360",
            "controller": "enabled",
            "min_log_level": "info",
        }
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
        foreign = [a for a in current.get("apps", []) if not a.get(MANAGED_KEY) and a.get("name") != "Desktop"]
        new = {"env": current.get("env", {}), "apps": self.build_apps(systems_with_games) + foreign}
        if new == current:
            return False
        SUNSHINE_DIR.mkdir(parents=True, exist_ok=True)
        APPS_FILE.write_text(json.dumps(new, indent=4, ensure_ascii=False), "utf-8")
        return True

    async def apply(self, systems_with_games: list[dict], stream_active: bool) -> dict:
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
        proc = await asyncio.create_subprocess_exec("systemctl", "--user", "restart", "retrohub-sunshine.service")
        await proc.wait()
