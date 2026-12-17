"""Stream-Sitzung: Launcher (Chromium-Kiosk) und Spiele (RetroArch) in der Sway-Sitzung steuern.

Ablauf:
  * TV-App wählt ein Spiel  -> request_launch(mode="app") merkt es vor
  * Moonlight startet die Sunshine-App "RetroHub" -> retrohub-session -> stream_start()
  * stream_start() startet das vorgemerkte Spiel, sonst den Launcher
  * Spielende: Stream beenden (TV-App-Modus) oder zurück zum Launcher
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import socket
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse, parse_qsl, urlunparse

from . import plat, retroarch

log = logging.getLogger("retrohub.session")

PENDING_TTL = 120  # Sekunden, die ein Spielwunsch aus der TV-App gültig bleibt
FAKE = os.environ.get("RETROHUB_FAKE_PROCS") == "1"


def runtime_dir() -> Path:
    if plat.WINDOWS:
        return Path(os.environ.get("TEMP", "."))
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def session_env() -> dict[str, str]:
    """Umgebung der Sway-Sitzung (WAYLAND_DISPLAY, SWAYSOCK) für gestartete Programme.
    Unter Windows laufen Spiele einfach auf dem Desktop des angemeldeten Benutzers."""
    env = dict(os.environ)
    if plat.WINDOWS:
        return env
    env.setdefault("XDG_RUNTIME_DIR", str(runtime_dir()))
    env_file = runtime_dir() / "retrohub-wayland.env"
    if env_file.is_file():
        for line in env_file.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    env.setdefault("WAYLAND_DISPLAY", "wayland-1")
    env.pop("DISPLAY", None)
    env["SDL_VIDEODRIVER"] = "wayland"
    return env


def chromium_binary() -> str | None:
    return plat.find_browser()


class Proc:
    """Kleiner Wrapper um einen Prozess mit eigener Prozessgruppe."""

    def __init__(self, name: str, proc: asyncio.subprocess.Process):
        self.name = name
        self.proc = proc
        self.started = time.time()

    @property
    def running(self) -> bool:
        return self.proc.returncode is None

    async def stop(self, grace: float = 4.0) -> None:
        if not self.running:
            return
        await asyncio.to_thread(plat.kill_tree, self.proc.pid, False)
        try:
            await asyncio.wait_for(self.proc.wait(), grace)
        except asyncio.TimeoutError:
            await asyncio.to_thread(plat.kill_tree, self.proc.pid, True)
            await self.proc.wait()


async def spawn(name: str, argv: list[str], env: dict[str, str], log_file: Path | None = None) -> Proc:
    if FAKE:
        argv = [sys.executable, "-c", "import time; time.sleep(3600)"]
    out = open(log_file, "ab") if log_file else asyncio.subprocess.DEVNULL
    try:
        proc = await asyncio.create_subprocess_exec(*argv, env=env, stdout=out, stderr=out,
                                                    stdin=asyncio.subprocess.DEVNULL, **plat.popen_kwargs())
    finally:
        if log_file:
            out.close()
    log.info("%s gestartet (pid %s): %s", name, proc.pid, " ".join(argv))
    return Proc(name, proc)


class SessionManager:
    def __init__(self, settings, library, events, log_dir: Path):
        self.settings = settings
        self.library = library
        self.events = events
        self.log_dir = log_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        self.stream_active = False
        self.stream_since: float | None = None
        self.stream_system: str | None = None
        self.pending: dict[str, Any] | None = None
        self.game: dict | None = None
        self.game_proc: Proc | None = None
        self.game_from_app = False
        self.launcher: Proc | None = None
        self._no_sandbox = os.environ.get("RETROHUB_CHROMIUM_NO_SANDBOX") == "1"
        self._lock = asyncio.Lock()
        self._changed = asyncio.Condition()
        self._watchers: set[asyncio.Task] = set()

    # ---------- Zustand ----------
    @property
    def state(self) -> str:
        if self.game_proc and self.game_proc.running:
            return "playing"
        if self.launcher and self.launcher.running:
            return "launcher"
        return "idle"

    def snapshot(self) -> dict:
        g = self.game if self.state == "playing" else None
        return {
            "state": self.state,
            "stream_active": self.stream_active,
            "stream_since": self.stream_since,
            "game": self.library.public(g) if g else None,
            "game_since": self.game_proc.started if g and self.game_proc else None,
            "pending": self.pending["game_id"] if self._pending_valid() else None,
        }

    async def _notify(self) -> None:
        self.events.publish({"type": "session", **self.snapshot()})
        async with self._changed:
            self._changed.notify_all()

    async def wait_change(self, timeout: float) -> None:
        async with self._changed:
            try:
                await asyncio.wait_for(self._changed.wait(), timeout)
            except asyncio.TimeoutError:
                pass

    def _pending_valid(self) -> bool:
        return bool(self.pending) and time.time() - self.pending["ts"] < PENDING_TTL

    def _watch(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._watchers.add(t)
        t.add_done_callback(self._watchers.discard)

    # ---------- Öffentliche Aktionen ----------
    async def request_launch(self, game_id: str, mode: str) -> dict:
        game = self.library.get(game_id)
        if not game:
            raise KeyError(game_id)
        general = self.settings.section("general")
        moonlight = {"pc_name": general["moonlight_pc_name"], "app_name": general["moonlight_app_name"]}
        if mode == "app" and self.stream_active and self.state == "playing" and self.game \
                and self.game.get("id") == game_id:
            # Dasselbe Spiel läuft noch (Stream nur getrennt): nicht neu starten, nur wieder verbinden
            return {"action": "resume_stream", "moonlight": moonlight}
        if mode == "app" and not self.stream_active:
            # Moonlight wird gleich gestartet und holt das Spiel ab
            self.pending = {"game_id": game_id, "ts": time.time()}
            await self._notify()
            return {"action": "start_stream", "moonlight": moonlight}
        # Stream läuft schon (Launcher im Stream oder Moonlight setzt eine Sitzung fort)
        await self.play(game, from_app=(mode == "app"))
        return {"action": "started" if mode != "app" else "resume_stream", "moonlight": moonlight}

    async def stream_start(self, system: str | None = None) -> dict:
        async with self._lock:
            self.stream_active = True
            self.stream_since = time.time()
            self.stream_system = system
        if self._pending_valid():
            game = self.library.get(self.pending["game_id"])
            self.pending = None
            if game:
                try:
                    await self.play(game, from_app=True)
                    return self.snapshot()
                except (OSError, FileNotFoundError) as exc:
                    log.error("Spielstart fehlgeschlagen: %s", exc)
                    self.events.publish({"type": "error", "message": f"Start fehlgeschlagen: {exc}"})
        self.pending = None
        await self.start_launcher(system)
        return self.snapshot()

    async def stream_stop(self, reason: str = "") -> dict:
        log.info("Stream wird beendet (%s)", reason or "angefordert")
        async with self._lock:
            if self.stream_active:
                self.pending = None
            # Sonst ist der Stream schon zu Ende und das ist nur Sunshines Aufräumen danach
            # („undo“). Ein Spielwunsch, den die TV-App inzwischen abgegeben hat, bleibt dann stehen.
            self.stream_active = False
            self.stream_since = None
        await self.stop_game()
        if self.launcher:
            await self.launcher.stop()
            self.launcher = None
        await self._notify()
        return self.snapshot()

    async def play(self, game: dict, from_app: bool = False) -> None:
        # Laufendes Spiel ersetzen: Referenz vorher lösen, damit dessen Watcher
        # das Ende nicht als "Spiel beendet -> Stream beenden" interpretiert.
        old, self.game_proc = self.game_proc, None
        if old and old.running:
            await self._stop_proc(old)
        argv, core = retroarch.build_command(self.settings, game)
        if not FAKE and not Path(argv[argv.index("-L") + 1]).is_file():
            self.events.publish({"type": "error", "message": f"Core „{core}“ ist nicht installiert."})
            raise FileNotFoundError(f"Core {core} fehlt")
        self.game = game
        self.game_from_app = from_app
        self.game_proc = await spawn("RetroArch", argv, session_env(), self.log_dir / "retroarch.log")
        self._watch(self._watch_game(self.game_proc, game))
        self._to_front(self.game_proc)
        await self._notify()

    async def stop_game(self) -> None:
        proc = self.game_proc
        if proc and proc.running:
            await self._stop_proc(proc)

    @staticmethod
    async def _stop_proc(proc: Proc) -> None:
        # Sauber beenden (speichert Autosave-State), danach hart. RetroArch will das Beenden zweimal
        # gedrückt haben (quit_press_twice – schützt vor versehentlichem Select+Start im Spiel).
        # Wer über RetroHub beendet, hat schon bestätigt: also gleich zweimal QUIT schicken.
        if FAKE:
            await proc.stop()
            return
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(b"QUIT", ("127.0.0.1", 55355))
                await asyncio.sleep(0.25)
                s.sendto(b"QUIT", ("127.0.0.1", 55355))
            await asyncio.wait_for(proc.proc.wait(), 5)
        except (OSError, asyncio.TimeoutError):
            await proc.stop()

    async def start_launcher(self, system: str | None = None) -> None:
        if self.launcher and self.launcher.running:
            self.events.publish({"type": "launcher", "system": system})
            return
        url = self.settings.get("general", "launcher_url")
        if system:
            parts = urlparse(url)
            q = dict(parse_qsl(parts.query))
            q["system"] = system
            url = urlunparse(parts._replace(query=urlencode(q)))
        exe = chromium_binary()
        if not exe and not FAKE:
            self.events.publish({"type": "error", "message": "Kein Browser für den Launcher gefunden (Chromium, Edge oder Chrome)."})
            return
        profile = Path(self.settings.get("paths", "cores")).parent / "chromium"
        if plat.WINDOWS:
            # Edge/Chrome im Vollbild-Kiosk; eigenes Profil, damit der normale Browser unberührt bleibt
            if "msedge" in Path(exe or "msedge").name.lower():
                argv = [exe or "msedge", "--kiosk", url, "--edge-kiosk-type=fullscreen"]
            else:
                argv = [exe, f"--app={url}", "--kiosk"]
        else:
            argv = [exe or "chromium", f"--app={url}", "--kiosk", "--ozone-platform=wayland"]
        argv += [f"--user-data-dir={profile}", "--no-first-run", "--noerrdialogs", "--disable-translate",
                "--disable-features=TranslateUI,MediaRouter", "--disable-session-crashed-bubble",
                "--password-store=basic", "--autoplay-policy=no-user-gesture-required",
                "--overscroll-history-navigation=0", "--hide-scrollbars", "--force-device-scale-factor=1"]
        if self._no_sandbox and not plat.WINDOWS:
            argv.append("--no-sandbox")
        self.launcher = await spawn("Launcher", argv, session_env(), self.log_dir / "launcher.log")
        self._watch(self._watch_launcher(self.launcher))
        self._to_front(self.launcher)
        await self._notify()

    # ---------- Überwachung ----------
    async def _watch_game(self, proc: Proc, game: dict) -> None:
        await proc.proc.wait()
        played = int(time.time() - proc.started)
        if played > 10:
            self.library.record_play(game["id"], played)
        log.info("Spiel beendet: %s (%ss, rc=%s)", game["title"], played, proc.proc.returncode)
        if proc is not self.game_proc:
            return  # wurde durch ein anderes Spiel ersetzt
        if self.stream_active:
            back = self.settings.get("general", "return_to_launcher")
            if self.game_from_app and not back:
                await self.stream_stop("Spiel beendet")
                return
            await self.start_launcher(self.stream_system)
            self._focus_launcher()
        await self._notify()

    async def _watch_launcher(self, proc: Proc) -> None:
        await proc.proc.wait()
        if proc is not self.launcher:
            return
        uptime = time.time() - proc.started
        log.warning("Launcher beendet (rc=%s nach %.0fs)", proc.proc.returncode, uptime)
        self.launcher = None
        if self.stream_active and self.state != "playing":
            if uptime > 5:
                await self.start_launcher(self.stream_system)
            elif not self._no_sandbox and not plat.WINDOWS:
                # Chromium startet in manchen Containern nicht mit Sandbox -> einmal ohne versuchen
                log.warning("Launcher sofort beendet – neuer Versuch ohne Chromium-Sandbox")
                self._no_sandbox = True
                await self.start_launcher(self.stream_system)
        await self._notify()

    @staticmethod
    def _to_front(proc: Proc | None) -> None:
        """Windows: Fenster eines aus dem Hintergrund gestarteten Programms nach vorn holen."""
        if plat.WINDOWS and proc and not FAKE:
            asyncio.get_running_loop().run_in_executor(None, plat.bring_to_front, proc.proc.pid)

    def _focus_launcher(self) -> None:
        if plat.WINDOWS:
            self._to_front(self.launcher)
            return
        swaymsg = shutil.which("swaymsg")
        if swaymsg and not FAKE:
            env = session_env()
            asyncio.get_running_loop().run_in_executor(None, lambda: os.spawnvpe(
                os.P_WAIT, swaymsg, [swaymsg, '[app_id="^chromium"] fullscreen enable, focus'], env))


async def apply_output(settings, data_dir: Path) -> None:
    """Auflösung/Bildrate der virtuellen Sway-Anzeige setzen (Datei für den nächsten Start + sofort live)."""
    if plat.WINDOWS:
        return  # Windows: Auflösung des echten Bildschirms; Sunshine passt den Stream an
    st = settings.section("stream")
    mode = f"{int(st['width'])}x{int(st['height'])}@{int(st['fps'])}Hz"
    conf = data_dir / "sway-output.conf"
    conf.write_text(f"output * mode {mode}\n", "utf-8")
    swaymsg = shutil.which("swaymsg")
    if swaymsg and not FAKE:
        proc = await asyncio.create_subprocess_exec(swaymsg, "output", "*", "mode", mode, env=session_env(),
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await proc.wait()
