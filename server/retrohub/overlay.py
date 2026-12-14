"""RetroHub-Menü im Spiel: PS-Taste kurz drücken -> Spiel pausiert, die TV-App zeigt ein Menü
(Spielstand speichern/laden, Controller und Akku, RetroArch-Menü, Spiel beenden).

Der Input-Daemon meldet den Tastendruck, hier wird RetroArch über seine Netzwerk-Befehle
(UDP 55355, nur localhost) pausiert und der Controller aufs Menü umgeschaltet. Zeigt keine
App das Menü an (z. B. Stream mit normalem Moonlight), läuft das Spiel nach kurzer Zeit weiter.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from pathlib import Path

log = logging.getLogger("retrohub.overlay")

RA_ADDR = ("127.0.0.1", 55355)
SHOW_TIMEOUT = 3.0   # so lange darf die App brauchen, um das Menü zu bestätigen
FAKE = os.environ.get("RETROHUB_FAKE_PROCS") == "1"


class RetroArchCmd:
    """Netzwerk-Befehle an das laufende RetroArch."""

    def __init__(self, addr: tuple[str, int] = RA_ADDR):
        self.addr = addr
        self.sent: list[str] = []   # für Tests

    def _send(self, cmd: str, want_reply: bool) -> str | None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.4)
            s.sendto(cmd.encode(), self.addr)
            if not want_reply:
                return None
            try:
                data, _ = s.recvfrom(4096)
            except (socket.timeout, OSError):
                return None
            return data.decode("utf-8", "replace").strip()

    async def send(self, cmd: str) -> None:
        self.sent.append(cmd)
        try:
            await asyncio.to_thread(self._send, cmd, False)
        except OSError as exc:
            log.debug("RetroArch-Befehl %s: %s", cmd, exc)

    async def status(self) -> str | None:
        """PLAYING, PAUSED, CONTENTLESS – oder None, wenn RetroArch nicht antwortet."""
        try:
            reply = await asyncio.to_thread(self._send, "GET_STATUS", True)
        except OSError:
            return None
        if reply and reply.startswith("GET_STATUS"):
            parts = reply.split()
            return parts[1] if len(parts) > 1 else None
        return None


class Overlay:
    def __init__(self, session, inputlink, events, settings, ra: RetroArchCmd | None = None, has_viewer=None):
        self.has_viewer = has_viewer or (lambda: True)
        self.session = session
        self.inputlink = inputlink
        self.events = events
        self.settings = settings
        self.ra = ra or RetroArchCmd()
        self.open = False
        self.shown = False
        self.paused_by_us = False
        self.opened_at = 0.0
        self._timeout: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def snapshot(self) -> dict:
        game = self.session.snapshot().get("game") if self.open else None
        states = self.states() if self.open else []
        autosave = bool(self.settings.get("retroarch", "autosave_state", True))
        return {"open": self.open, "game": game, "has_state": bool(states), "states": states, "autosave": autosave}

    def _state_files(self) -> list[tuple[int, Path]]:
        """Spielstände des laufenden Spiels: (Slot, Datei), neueste zuerst – ohne den automatischen."""
        game = self.session.game
        if not game:
            return []
        out = []
        try:
            states = Path(self.settings.get("paths", "saves")) / "states"
            stem = Path(game["path"]).stem
            for f in states.glob(f"**/{glob_escape(stem)}.state*"):
                suffix = f.name[len(stem) + len(".state"):]
                if suffix == "" or suffix.isdigit():
                    out.append((int(suffix or 0), f))
            out.sort(key=lambda x: x[1].stat().st_mtime, reverse=True)
        except (OSError, KeyError, TypeError, ValueError):
            return []
        return out

    def states(self, limit: int = 3) -> list[dict]:
        """Die letzten Spielstände mit Zeit und ob es ein Vorschaubild gibt."""
        out = []
        for slot, f in self._state_files()[:limit]:
            try:
                mtime = int(f.stat().st_mtime)
            except OSError:
                continue
            thumb = f.with_name(f.name + ".png")
            out.append({"slot": slot, "time": mtime, "thumb": thumb.is_file(),
                        "v": int(thumb.stat().st_mtime) if thumb.is_file() else 0})
        return out

    def thumb_path(self, slot: int) -> Path | None:
        for s, f in self._state_files():
            if s == slot:
                p = f.with_name(f.name + ".png")
                return p if p.is_file() else None
        return None

    def has_state(self) -> bool:
        """Gibt es einen Spielstand, den „Laden“ holen kann? (nicht den automatischen)"""
        return bool(self._state_files())

    async def home_tap(self, pad: int | None = None) -> None:
        if self.session.state != "playing":
            return
        if self.open:
            await self.close()
            return
        if not self.has_viewer():
            return  # keine RetroHub-App verbunden (z. B. normales Moonlight) – PS-Taste nicht abfangen
        await self.show(pad)

    async def show(self, pad: int | None = None) -> dict:
        async with self._lock:
            if self.open or self.session.state != "playing":
                return self.snapshot()
            self.open, self.shown, self.opened_at = True, False, time.monotonic()
            st = None if FAKE else await self.ra.status()
            if st in ("PLAYING", None):
                await self.ra.send("PAUSE_TOGGLE")
                self.paused_by_us = True
            await self.inputlink.set_capture(True)
            log.info("RetroHub-Menü geöffnet (Spieler %s)", pad)
            self.events.publish({"type": "overlay", **self.snapshot(), "pad": pad})
            if self._timeout:
                self._timeout.cancel()
            self._timeout = asyncio.create_task(self._expect_shown())
            return self.snapshot()

    async def _expect_shown(self) -> None:
        await asyncio.sleep(SHOW_TIMEOUT)
        if self.open and not self.shown:
            log.info("Keine App zeigt das RetroHub-Menü – Spiel läuft weiter")
            await self.close()

    def ack(self) -> None:
        if self.open:
            self.shown = True

    async def close(self, resume: bool = True) -> dict:
        async with self._lock:
            if not self.open:
                return self.snapshot()
            self.open = False
            if self._timeout and self._timeout is not asyncio.current_task():
                self._timeout.cancel()
            self._timeout = None
            if resume and self.paused_by_us and self.session.state == "playing":
                st = None if FAKE else await self.ra.status()
                if st in ("PAUSED", None):
                    await self.ra.send("PAUSE_TOGGLE")
            self.paused_by_us = False
            await self.inputlink.set_capture(False)
            self.events.publish({"type": "overlay", "open": False})
            return self.snapshot()

    async def action(self, name: str, slot: int | None = None) -> dict:
        """Aktion aus dem Menü. Rückgabe: {"ok", "message"?, "open"}"""
        if name == "shown":
            self.ack()
            return {"ok": True, **self.snapshot()}
        if name == "close":
            return {"ok": True, **(await self.close())}
        if not self.open:
            return {"ok": False, "message": "Das Menü ist nicht mehr offen.", **self.snapshot()}
        if name == "save":
            await self.ra.send("SAVE_STATE")
            await asyncio.sleep(0.8)  # RetroArch schreibt Datei und Vorschaubild
            self.events.publish({"type": "overlay_msg", "text": "Spielstand gespeichert"})
            return {"ok": True, "message": "Spielstand gespeichert", **self.snapshot(), "has_state": True}
        if name == "load":
            if slot is None:
                await self.ra.send("LOAD_STATE")
            else:
                await self.ra.send(f"LOAD_STATE_SLOT {int(slot)}")
            await self.close()
            return {"ok": True, "message": "Spielstand geladen", **self.snapshot()}
        if name == "menu":
            await self.close()
            await asyncio.sleep(0.15)
            await self.ra.send("MENU_TOGGLE")
            return {"ok": True, **self.snapshot()}
        if name == "quit":
            await self.close(resume=False)
            await self.session.stop_game()
            return {"ok": True, **self.snapshot()}
        return {"ok": False, "message": "Unbekannte Aktion", **self.snapshot()}

    async def session_changed(self, state: str) -> None:
        if self.open and state != "playing":
            await self.close(resume=False)


def glob_escape(name: str) -> str:
    return "".join(f"[{c}]" if c in "[]*?" else c for c in name)
