"""Controller einschalten weckt den Fire TV – wie bei einer Konsole.

Über ADB im Netzwerk: Fire TV aufwecken, HOME drücken (dabei schaltet der Fire TV den Fernseher
über HDMI-CEC ein) und die RetroHub-App öffnen. Am Fire TV muss dafür unter Einstellungen → Mein Fire TV →
Entwickleroptionen „ADB-Debugging“ an sein; beim ersten Mal fragt der Fernseher, ob er
diesem Rechner vertraut („Immer erlauben“).
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time

log = logging.getLogger("retrohub.wake")

APP_COMPONENT = "de.retrohub.tv/de.retrohub.tv.LauncherActivity"
COOLDOWN = 60.0
FAKE = os.environ.get("RETROHUB_FAKE_PROCS") == "1"


class FireTvWake:
    def __init__(self, settings):
        self.settings = settings
        self.last_try = 0.0
        self.last: dict = {"time": None, "ok": None, "message": ""}
        self._lock = asyncio.Lock()
        self.calls: list[list[str]] = []   # für Tests

    def snapshot(self) -> dict:
        cfg = self.settings.section("wake")
        return {**self.last, "enabled": bool(cfg.get("enabled")), "adb": bool(shutil.which("adb")) or FAKE}

    async def _adb(self, *args: str, timeout: float = 8.0) -> tuple[int, str]:
        self.calls.append(list(args))
        if FAKE:
            return 0, "connected" if args and args[0] == "connect" else ""
        exe = shutil.which("adb")
        if not exe:
            return 127, "adb fehlt – im Container retrohub-update ausführen"
        try:
            proc = await asyncio.create_subprocess_exec(exe, *args, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
            return proc.returncode or 0, out.decode("utf-8", "replace").strip()
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except (ProcessLookupError, UnboundLocalError):
                pass
            return 124, "Fire TV antwortet nicht"
        except OSError as exc:
            return 1, str(exc)

    async def wake(self, reason: str = "", force: bool = False) -> dict:
        """Fire TV wecken und die App öffnen. force = auch innerhalb der Sperrzeit (Testknopf)."""
        cfg = self.settings.section("wake")
        host = (cfg.get("firetv_host") or "").strip()
        if not host:
            return self._done(False, "Keine Adresse für den Fire TV eingetragen")
        if not force and (not cfg.get("enabled") or time.monotonic() - self.last_try < COOLDOWN):
            return self.snapshot()
        async with self._lock:
            self.last_try = time.monotonic()
            target = host if ":" in host else f"{host}:5555"
            code, out = await self._adb("connect", target)
            if code != 0 or ("connected" not in out and "already" not in out):
                return self._done(False, _explain(out) or "Fire TV nicht erreichbar")
            code, out = await self._adb("-s", target, "shell", "input", "keyevent", "KEYCODE_WAKEUP")
            if code != 0:
                return self._done(False, _explain(out) or "Wecken fehlgeschlagen")
            # Nur WAKEUP weckt den Fire TV, schickt aber kein CEC an den Fernseher. Die HOME-Taste
            # macht den Fire TV zur aktiven Quelle („One Touch Play“) – dann geht der Fernseher an.
            await asyncio.sleep(0.4)
            await self._adb("-s", target, "shell", "input", "keyevent", "KEYCODE_HOME")
            if cfg.get("open_app", True):
                await asyncio.sleep(1.5)  # Startseite erst aufbauen lassen, sonst überdeckt sie die App
                code, out = await self._adb("-s", target, "shell", "am", "start", "-n", APP_COMPONENT)
                if code != 0 or "Error" in out:
                    return self._done(False, _explain(out) or "App ließ sich nicht öffnen")
            log.info("Fire TV geweckt%s", f" ({reason})" if reason else "")
            return self._done(True, "Fire TV geweckt" + (" und RetroHub geöffnet" if cfg.get("open_app", True) else ""))

    def _done(self, ok: bool, message: str) -> dict:
        self.last = {"time": time.time(), "ok": ok, "message": message}
        if not ok:
            log.warning("Fire TV wecken: %s", message)
        return self.snapshot()


def _explain(out: str) -> str:
    low = out.lower()
    if "unauthorized" in low:
        return "Am Fernseher „USB-Debugging zulassen?“ mit „Immer erlauben“ bestätigen und nochmal testen"
    if "refused" in low or "unable to connect" in low or "failed to connect" in low:
        return "Fire TV lehnt ab – ist „ADB-Debugging“ in den Entwickleroptionen an?"
    if "no route" in low or "timed out" in low or "antwortet nicht" in low:
        return "Fire TV nicht erreichbar – Adresse prüfen, Gerät im Netz?"
    return out.splitlines()[-1][:160] if out else ""
