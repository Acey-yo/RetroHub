"""Verbindung zum Input-Daemon (retrohub-inputd): Unix-Socket (Linux) bzw. TCP auf 127.0.0.1 (Windows),
jeweils JSON-Zeilen."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Awaitable, Callable

from . import plat
from .config import RUN_DIR

log = logging.getLogger("retrohub.inputlink")
SOCKET = RUN_DIR / "inputd.sock"
TCP_PORT = int(os.environ.get("RETROHUB_INPUTD_PORT", "48201"))


class InputLink:
    def __init__(self, events, socket_path: Path = SOCKET):
        self.events = events
        self.socket_path = socket_path
        self.status: dict = {"online": False, "esp32": [], "pads": []}
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self._config: dict = {}
        # Bausteine der Daemon-Konfiguration
        self._input: dict = {}
        self._playing = False
        self._capture = False
        self._allow_new = False
        self._profiles: dict = {}
        # Rückrufe (vom API-Modul gesetzt)
        self.on_status: Callable[[dict], dict | None] | None = None
        self.on_home_tap: Callable[[dict], Awaitable[None]] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        while True:
            try:
                if plat.WINDOWS:
                    reader, writer = await asyncio.open_connection("127.0.0.1", TCP_PORT)
                else:
                    reader, writer = await asyncio.open_unix_connection(str(self.socket_path))
            except OSError:
                if self.status.get("online"):
                    self.status = {"online": False, "esp32": [], "pads": []}
                    self._publish_status()
                await asyncio.sleep(3)
                continue
            self._writer = writer
            log.info("Mit Input-Daemon verbunden")
            if self._config:
                await self.send({"cmd": "config", **self._config})
            try:
                while line := await reader.readline():
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    self._handle(msg)
            except (ConnectionError, asyncio.IncompleteReadError):
                pass
            finally:
                self._writer = None
                writer.close()
            self.status["online"] = False
            self._publish_status()
            await asyncio.sleep(1)

    def _publish_status(self) -> None:
        extra = None
        if self.on_status:
            try:
                extra = self.on_status(self.status)
            except Exception:  # noqa: BLE001 – Status darf nie hängen bleiben
                log.exception("Controller-Status nicht verarbeitet")
        self.events.publish({"type": "controllers", **self.status, **(extra or {})})

    def _handle(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "status":
            self.status = {"online": True, "esp32": msg.get("esp32", []), "pads": msg.get("pads", []),
                           "driver": msg.get("driver")}
            self._publish_status()
        elif kind == "nav":
            self.events.publish(msg)
        elif kind == "home_tap" and self.on_home_tap:
            asyncio.create_task(self.on_home_tap(msg))

    async def send(self, msg: dict) -> bool:
        if not self._writer:
            return False
        try:
            self._writer.write((json.dumps(msg) + "\n").encode())
            await self._writer.drain()
            return True
        except (ConnectionError, RuntimeError):
            return False

    async def _push(self) -> None:
        self._config = {
            "allow_new": self._allow_new,
            # Menü-Navigation nur außerhalb von Spielen (im Spiel: nur im RetroHub-Menü = capture)
            "nav": bool(self._input.get("nav_from_controllers", True)) and not self._playing,
            "deadzone": float(self._input.get("deadzone", 0.12)),
            "fixed_slots": self._input.get("fixed_slots", {}),
            "profiles": self._profiles,
            "capture": self._capture,
        }
        await self.send({"cmd": "config", **self._config})

    async def configure(self, input_settings: dict | None = None, playing: bool | None = None) -> None:
        if input_settings is not None:
            self._input = dict(input_settings)
        if playing is not None:
            self._playing = playing
        await self._push()

    async def set_capture(self, on: bool) -> None:
        self._capture = on
        await self._push()

    async def set_allow_new(self, on: bool) -> None:
        self._allow_new = on
        await self._push()

    async def set_profiles(self, profiles: dict) -> None:
        self._profiles = profiles
        await self._push()

    @property
    def capture(self) -> bool:
        return self._capture
