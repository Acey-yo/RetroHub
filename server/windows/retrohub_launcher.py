"""RetroHub für Windows: startet beim Anmelden im Hintergrund.

* Input-Daemon (ESP32-Empfänger -> virtuelle Xbox-Pads) als eigener Prozess, wird bei Absturz neu gestartet
* RetroHub-Server (Web-Oberfläche, API, Spielstart) auf Port 8787
* Symbol im Infobereich: Einstellungen öffnen, Spieleordner, Logs, Beenden

Start: pythonw.exe retrohub_launcher.py   (macht der Autostart-Eintrag des Installers)
       python.exe retrohub_launcher.py --console   (zum Testen, Logs auch im Fenster)
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import winenv  # noqa: E402

log = logging.getLogger("retrohub.launcher")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def admin_url() -> str:
    return f"http://localhost:{winenv.HTTP_PORT}/admin/"


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{winenv.HTTP_PORT}/api/info", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def setup_logging(console: bool) -> Path:
    logs = winenv.data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.handlers.RotatingFileHandler(
        logs / "retrohub.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")]
    if console and sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return logs


class InputDaemon:
    """Hält den Input-Daemon am Laufen."""

    def __init__(self, logs: Path):
        self.logs = logs
        self.proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="inputd", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        script = winenv.SERVER / "inputd" / "retrohub_inputd.py"
        while not self._stop.is_set():
            args = [winenv.python_exe(gui=True), str(script), "--log-file", str(self.logs / "inputd.log")]
            try:
                self.proc = subprocess.Popen(args, cwd=str(winenv.SERVER), creationflags=CREATE_NO_WINDOW,
                                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
                log.info("Input-Daemon gestartet (pid %s)", self.proc.pid)
                rc = self.proc.wait()
            except OSError as exc:
                log.error("Input-Daemon startet nicht: %s", exc)
                rc = -1
            if self._stop.is_set():
                break
            log.warning("Input-Daemon beendet (rc=%s) – Neustart in 3 s", rc)
            self._stop.wait(3)

    def stop(self) -> None:
        self._stop.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class Server:
    """uvicorn in einem eigenen Thread (der Hauptthread gehört dem Symbol im Infobereich)."""

    def __init__(self):
        import uvicorn
        self.config = uvicorn.Config("retrohub.api:app", host="0.0.0.0", port=winenv.HTTP_PORT,
                                     log_config=None, proxy_headers=True, forwarded_allow_ips="*")
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self._run, name="server", daemon=True)
        self.failed = False

    def _run(self) -> None:
        try:
            self.server.run()
        except BaseException:  # noqa: BLE001
            log.exception("RetroHub-Server ist abgestürzt")
            self.failed = True

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(15)


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.startfile(str(path))  # noqa: S606 – Explorer öffnen


def tray(server: Server, inputd: InputDaemon, logs: Path) -> bool:
    """Symbol im Infobereich. False, wenn pystray fehlt."""
    try:
        import pystray
        from PIL import Image
    except ImportError:
        return False
    icon_file = Path(__file__).with_name("retrohub.ico")
    try:
        image = Image.open(icon_file)
    except OSError:
        image = Image.new("RGB", (64, 64), "#ff5a36")

    def quit_app(icon, _item=None):
        log.info("RetroHub wird beendet (Infobereich)")
        icon.visible = False
        inputd.stop()
        server.stop()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("RetroHub öffnen", lambda *_: webbrowser.open(admin_url()), default=True),
        pystray.MenuItem("Spieleordner öffnen", lambda *_: open_folder(winenv.root_dir())),
        pystray.MenuItem("Logs öffnen", lambda *_: open_folder(logs)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Beenden", quit_app),
    )
    icon = pystray.Icon("RetroHub", image, f"RetroHub – {admin_url()}", menu)

    def watch(icon_obj):
        icon_obj.visible = True
        while server.thread.is_alive():
            time.sleep(1)
        if server.failed:
            icon_obj.notify("RetroHub ist abgestürzt. Details unter „Logs öffnen“.", "RetroHub")
            time.sleep(10)
        inputd.stop()
        icon_obj.stop()

    icon.run(setup=watch)
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="RetroHub für Windows")
    ap.add_argument("--console", action="store_true", help="Logs auch im Fenster, ohne Infobereich")
    ap.add_argument("--open", action="store_true", help="nach dem Start die Einstellungen öffnen")
    args = ap.parse_args()

    winenv.apply_env()
    logs = setup_logging(args.console)

    if already_running():
        log.info("RetroHub läuft schon – öffne nur die Einstellungen")
        if args.open or not args.console:
            webbrowser.open(admin_url())
        return 0
    if not port_free(winenv.HTTP_PORT):
        log.error("Port %d ist belegt – läuft noch ein anderes Programm darauf?", winenv.HTTP_PORT)
        return 1

    run = winenv.data_dir() / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "launcher.pid").write_text(str(os.getpid()), "ascii")
    log.info("RetroHub startet (Ordner %s)", winenv.root_dir())

    inputd = InputDaemon(logs)
    inputd.start()
    server = Server()
    server.start()
    if args.open:
        def open_later():
            for _ in range(60):
                if already_running():
                    webbrowser.open(admin_url())
                    return
                time.sleep(1)
        threading.Thread(target=open_later, daemon=True).start()

    try:
        if args.console or not tray(server, inputd, logs):
            while server.thread.is_alive():
                server.thread.join(1)
    except KeyboardInterrupt:
        pass
    finally:
        inputd.stop()
        if server.thread.is_alive():
            server.stop()
        try:
            (run / "launcher.pid").unlink()
        except OSError:
            pass
    return 1 if server.failed else 0


if __name__ == "__main__":
    sys.exit(main())
