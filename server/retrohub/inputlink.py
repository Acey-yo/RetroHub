"""Verbindung zum Input-Daemon (retrohub-inputd) über einen Unix-Socket (JSON-Zeilen)."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from .config import RUN_DIR

log = logging.getLogger("retrohub.inputlink")
SOCKET = RUN_DIR / "inputd.sock"


class InputLink:
    def __init__(self, events, socket_path: Path = SOCKET):
        self.events = events
        self.socket_path = socket_path
        self.status: dict = {"online": False, "esp32": [], "pads": []}
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self._config: dict = {}

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        while True:
            try:
                reader, writer = await asyncio.open_unix_connection(str(self.socket_path))
            except OSError:
                if self.status.get("online"):
                    self.status = {"online": False, "esp32": [], "pads": []}
                    self.events.publish({"type": "controllers", **self.status})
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
            self.events.publish({"type": "controllers", **self.status})
            await asyncio.sleep(1)

    def _handle(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "status":
            self.status = {"online": True, "esp32": msg.get("esp32", []), "pads": msg.get("pads", [])}
            self.events.publish({"type": "controllers", **self.status})
        elif kind == "nav":
            self.events.publish(msg)

    async def send(self, msg: dict) -> bool:
        if not self._writer:
            return False
        try:
            self._writer.write((json.dumps(msg) + "\n").encode())
            await self._writer.drain()
            return True
        except (ConnectionError, RuntimeError):
            return False

    async def configure(self, input_settings: dict, playing: bool) -> None:
        self._config = {
            "allow_new": bool(input_settings.get("allow_new_controllers", True)),
            "nav": bool(input_settings.get("nav_from_controllers", True)) and not playing,
            "deadzone": float(input_settings.get("deadzone", 0.12)),
            "fixed_slots": input_settings.get("fixed_slots", {}),
        }
        await self.send({"cmd": "config", **self._config})
