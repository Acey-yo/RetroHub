"""RetroHub spielen (Windows): dieselbe Oberfläche wie auf dem Fire TV, im Vollbild auf diesem PC.

* Ein kleiner Dienst auf 127.0.0.1:8788 liefert die Couch-Oberfläche und reicht /api und /ws an den
  gewählten RetroHub-Server weiter.
* Spiel wählen:
  - Server läuft auf diesem PC: RetroArch startet direkt hier (kein Stream).
  - Server woanders (z. B. Proxmox): Moonlight holt das Spiel per Stream; beim ersten Mal koppelt sich
    Moonlight automatisch mit Sunshine (wie die Fire-TV-App).
* Fenster schließen = Player beendet.

Start: pythonw.exe player.py   (Startmenü „RetroHub spielen“)
"""
from __future__ import annotations

import asyncio
import ctypes
import ipaddress
import json
import logging
import logging.handlers
import os
import random
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import winenv  # noqa: E402

sys.path.insert(0, str(winenv.SERVER))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from retrohub import plat  # noqa: E402

try:
    from websockets.asyncio.client import connect as ws_connect
except ImportError:  # ältere websockets-Versionen
    from websockets import connect as ws_connect

log = logging.getLogger("retrohub.player")

PORT = 8788
SERVER_PORT = 8787
APPDATA = Path(os.environ.get("APPDATA") or Path.home()) / "RetroHub"
LOCALDATA = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "RetroHub"
CONF = APPDATA / "player.json"
MOONLIGHT = winenv.APP / "moonlight" / "Moonlight.exe"
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade",
       "content-encoding", "accept-encoding", "proxy-connection", "te", "trailer"}


class PairError(RuntimeError):
    pass


# ---------------------------------------------------------------- Netz
def normalize(address: str) -> str:
    """'http://192.168.1.5:8787/admin' -> '192.168.1.5:8787'; ohne Port -> :8787."""
    a = address.strip()
    for prefix in ("http://", "https://"):
        if a.lower().startswith(prefix):
            a = a[len(prefix):]
    a = a.split("/", 1)[0].strip()
    if not a:
        return ""
    if a.startswith("["):  # IPv6 mit Port
        return a if "]:" in a else f"{a}:{SERVER_PORT}"
    if a.count(":") == 1:
        return a
    if a.count(":") > 1:
        return f"[{a}]:{SERVER_PORT}"
    return f"{a}:{SERVER_PORT}"


def host_of(server: str) -> str:
    host = server.rsplit(":", 1)[0]
    return host.strip("[]")


def local_ips() -> set[str]:
    ips = {"127.0.0.1", "::1"}
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    try:  # Adresse der Standardroute (ohne etwas zu senden)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return ips


def is_local(host: str) -> bool:
    try:
        resolved = {ai[4][0] for ai in socket.getaddrinfo(host, None)}
    except OSError:
        return False
    return bool(resolved & local_ips()) or any(ipaddress.ip_address(ip).is_loopback for ip in resolved)


def screen_size() -> tuple[int, int]:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        return ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
    except (AttributeError, OSError):
        return 1920, 1080


# ---------------------------------------------------------------- Player
class Player:
    def __init__(self):
        self.conf: dict = {}
        try:
            self.conf = json.loads(CONF.read_text("utf-8"))
        except (OSError, ValueError):
            pass
        self.local = False
        self.paired: set[str] = set()
        self.moonlight: subprocess.Popen | None = None
        self.browser: subprocess.Popen | None = None
        self.server_obj: uvicorn.Server | None = None
        self._pair_lock = threading.Lock()
        if self.server:
            self.local = is_local(host_of(self.server))

    @property
    def server(self) -> str:
        return self.conf.get("server", "")

    @property
    def base(self) -> str:
        return f"http://{self.server}"

    def set_server(self, server: str) -> None:
        self.conf["server"] = server
        self.local = is_local(host_of(server))
        CONF.parent.mkdir(parents=True, exist_ok=True)
        CONF.write_text(json.dumps(self.conf, indent=1), "utf-8")
        log.info("Server: %s (%s)", server, "dieser PC" if self.local else "Stream")

    # ---------- Moonlight ----------
    def _ml(self, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
        return subprocess.run([str(MOONLIGHT), *args], capture_output=True, text=True, errors="replace",
                              timeout=timeout)

    def ensure_paired(self, host: str) -> None:
        """Moonlight mit Sunshine auf dem Server koppeln (einmalig). Blockiert bis zu ~40 s."""
        with self._pair_lock:
            if host in self.paired:
                return
            try:
                if self._ml("list", host, timeout=25).returncode == 0:
                    self.paired.add(host)
                    return
            except subprocess.TimeoutExpired:
                pass
            pin = f"{random.randint(0, 9999):04d}"
            log.info("Koppeln mit %s (PIN %s)", host, pin)
            proc = subprocess.Popen([str(MOONLIGHT), "pair", host, "--pin", pin])
            time.sleep(1.0)
            name = f"PC {os.environ.get('COMPUTERNAME', '')}".strip()
            detail = ""
            try:
                r = httpx.post(f"{self.base}/api/tv/pair", json={"pin": pin, "name": name}, timeout=25)
                if r.status_code != 200:
                    detail = r.json().get("detail", f"Fehler {r.status_code}")
            except (httpx.HTTPError, ValueError) as exc:
                detail = str(exc)
            if detail:
                # Automatisches Koppeln aus: PIN von Hand in RetroHub eintragen – Moonlight wartet so lange
                threading.Thread(target=self._wait_pair, args=(proc, host, 180), daemon=True).start()
                raise PairError(f"Koppeln mit RetroHub: in den RetroHub-Einstellungen unter „Stream“ die PIN "
                                f"{pin} eingeben, dann das Spiel noch einmal starten. ({detail})")
            if not self._wait_pair(proc, host, 40):
                raise PairError("Moonlight konnte sich nicht mit dem Server koppeln.")

    def _wait_pair(self, proc: subprocess.Popen, host: str, timeout: float) -> bool:
        try:
            rc = proc.wait(timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            return False
        if rc == 0:
            self.paired.add(host)
            log.info("Mit %s gekoppelt", host)
            return True
        return False

    def start_stream(self, host: str, app: str) -> None:
        if self.moonlight and self.moonlight.poll() is None:
            return  # läuft schon – das Spiel wechselt im laufenden Stream
        w, h = screen_size()
        args = [str(MOONLIGHT), "stream", host, app, "--display-mode", "fullscreen",
                "--resolution", f"{w}x{h}", "--fps", "60"]
        log.info("Moonlight: %s", " ".join(args[1:]))
        self.moonlight = subprocess.Popen(args)

    # ---------- Spiel auf diesem PC: danach die Übersicht wieder nach vorn ----------
    def watch_local_game(self) -> None:
        """Nach dem Spiel liegt sonst evtl. ein anderes Fenster vorn statt der Übersicht."""
        self._watch_id = getattr(self, "_watch_id", 0) + 1
        my_id = self._watch_id

        def run():
            seen_playing = False
            for _ in range(60 * 60 * 12):
                if my_id != self._watch_id:
                    return  # neues Spiel, neuer Beobachter
                try:
                    state = httpx.get(f"{self.base}/api/session", timeout=5).json().get("state")
                except (httpx.HTTPError, ValueError):
                    state = None
                if state == "playing":
                    seen_playing = True
                elif seen_playing and state is not None:
                    if self.browser and self.browser.poll() is None:
                        plat.bring_to_front(self.browser.pid, timeout=5)
                    return
                time.sleep(1)

        threading.Thread(target=run, daemon=True).start()

    # ---------- Beenden ----------
    def shutdown(self) -> None:
        if self.browser and self.browser.poll() is None:
            plat.kill_tree(self.browser.pid, True)
        if self.server_obj:
            self.server_obj.should_exit = True


player = Player()
app = FastAPI(title="RetroHub spielen")
_client: tuple[str, httpx.AsyncClient] | None = None


def client() -> httpx.AsyncClient:
    """Verbindung zum gewählten Server (neu, wenn ein anderer gewählt wurde)."""
    global _client
    if _client is None or _client[0] != player.base:
        _client = (player.base, httpx.AsyncClient(base_url=player.base, timeout=30))
    return _client[1]


def _err(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


@app.get("/")
async def root():
    return RedirectResponse("/couch/?mode=player" if player.server else "/player/setup")


@app.get("/player/setup")
async def setup_page():
    return FileResponse(winenv.WEB / "player" / "setup.html")


@app.get("/player/api/state")
async def state():
    return {"server": player.server, "local": player.local, "moonlight": plat.is_file(MOONLIGHT)}


async def _probe(c: httpx.AsyncClient, address: str) -> dict | None:
    try:
        r = await c.get(f"http://{address}/api/info")
        info = r.json()
        if r.status_code == 200 and "version" in info:
            return {"address": address, "name": info.get("name") or "RetroHub", "version": info["version"],
                    "local": is_local(host_of(address))}
    except (httpx.HTTPError, ValueError):
        pass
    return None


@app.get("/player/api/discover")
async def discover():
    """Wie die Fire-TV-App: das eigene /24-Netz nach RetroHub (Port 8787) absuchen."""
    candidates = [f"127.0.0.1:{SERVER_PORT}"]
    for ip in sorted(local_ips()):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version == 4 and addr.is_private and not addr.is_loopback:
            net = ipaddress.ip_network(f"{ip}/24", strict=False)
            candidates += [f"{h}:{SERVER_PORT}" for h in net.hosts() if str(h) != ip]
    sem = asyncio.Semaphore(96)
    async with httpx.AsyncClient(timeout=httpx.Timeout(0.8, connect=0.6)) as c:
        async def one(a):
            async with sem:
                return await _probe(c, a)
        found = [x for x in await asyncio.gather(*(one(a) for a in candidates)) if x]
    # Der eigene PC zuerst; doppelte (127.0.0.1 und eigene IP) zusammenfassen
    seen, out = set(), []
    for f in sorted(found, key=lambda f: (not f["local"], f["address"])):
        key = "local" if f["local"] else f["address"]
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


@app.post("/player/api/server")
async def choose_server(request: Request):
    body = await request.json()
    server = normalize(str(body.get("address", "")))
    if not server:
        return _err(400, "Bitte eine Adresse eingeben.")
    async with httpx.AsyncClient(timeout=5) as c:
        found = await _probe(c, server)
    if not found:
        return _err(404, f"Unter {server} antwortet kein RetroHub.")
    player.set_server(server)
    return {"ok": True, **found}


@app.post("/player/api/quit")
async def quit_player():
    threading.Timer(0.3, player.shutdown).start()
    return {"ok": True}


@app.post("/api/launch")
async def launch(request: Request):
    if not player.server:
        return _err(409, "Kein RetroHub-Server gewählt.")
    body = await request.json()
    host = host_of(player.server)
    if player.local:
        body["mode"] = "stream"  # Server auf diesem PC: Spiel direkt hier starten
    else:
        if not plat.is_file(MOONLIGHT):
            return _err(409, "Moonlight fehlt oder ist nicht lesbar – RetroHub-Installer erneut ausführen.")
        try:
            await asyncio.to_thread(player.ensure_paired, host)
        except PairError as exc:
            return _err(409, str(exc))
        except OSError as exc:
            return _err(500, f"Moonlight startet nicht: {exc}")
        body["mode"] = "app"
    try:
        r = await client().post("/api/launch", json=body)
    except httpx.HTTPError as exc:
        return _err(502, f"RetroHub-Server nicht erreichbar: {exc}")
    try:
        data = r.json()
    except ValueError:
        return Response(r.content, status_code=r.status_code)
    if r.status_code == 200:
        if player.local:
            data["player"] = "local"
            player.watch_local_game()
        else:
            app_name = (data.get("moonlight") or {}).get("app_name") or "RetroHub"
            try:
                await asyncio.to_thread(player.start_stream, host, app_name)
            except OSError as exc:
                return _err(500, f"Moonlight startet nicht: {exc}")
            data["player"] = "moonlight"
    return JSONResponse(data, status_code=r.status_code)


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"])
async def proxy(path: str, request: Request):
    if not player.server:
        return _err(503, "Kein RetroHub-Server gewählt.")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    try:
        r = await client().request(request.method, f"/api/{path}", params=request.query_params,
                                   content=await request.body(), headers=headers)
    except httpx.HTTPError as exc:
        return _err(502, f"RetroHub-Server {player.server} nicht erreichbar ({exc.__class__.__name__}).")
    out = {k: v for k, v in r.headers.items() if k.lower() not in HOP}
    return Response(r.content, status_code=r.status_code, headers=out)


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    if not player.server:
        await websocket.close()
        return
    try:
        async with ws_connect(f"ws://{player.server}/ws", open_timeout=5) as upstream:
            async def down():
                async for msg in upstream:
                    await (websocket.send_text(msg) if isinstance(msg, str) else websocket.send_bytes(msg))

            async def up():
                while True:
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    if msg.get("text") is not None:
                        await upstream.send(msg["text"])
                    elif msg.get("bytes") is not None:
                        await upstream.send(msg["bytes"])

            tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except (OSError, WebSocketDisconnect, asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001
        log.info("WebSocket beendet: %s", exc.__class__.__name__)
    try:
        await websocket.close()
    except (RuntimeError, WebSocketDisconnect):
        pass


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception):
    """Grund mitschicken statt nur „Internal Server Error“ (Traceback steht im player.log)."""
    msg = str(exc) or exc.__class__.__name__
    if isinstance(exc, PermissionError):
        msg = f"Kein Zugriff: {exc.filename or msg} – RetroHub-Installer erneut ausführen"
    return JSONResponse({"detail": f"Interner Fehler: {msg}"}, status_code=500)


# Oberfläche aus dem installierten Ordner (passt immer zum Player)
app.mount("/couch", StaticFiles(directory=winenv.WEB / "couch", html=True), name="couch")
app.mount("/shared", StaticFiles(directory=winenv.WEB / "shared"), name="shared")


# ---------------------------------------------------------------- Start
def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def open_window(url: str) -> subprocess.Popen | None:
    exe = plat.find_browser()
    if not exe:
        webbrowser.open(url)
        return None
    profile = LOCALDATA / "player-browser"
    args = [exe, f"--app={url}", "--start-fullscreen", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-features=Translate,TranslateUI",
            "--autoplay-policy=no-user-gesture-required"]
    return subprocess.Popen(args)


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="RetroHub spielen")
    ap.add_argument("--headless", action="store_true", help="ohne Fenster (Tests): nur der Dienst auf Port 8788")
    args = ap.parse_args()
    LOCALDATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.handlers.RotatingFileHandler(LOCALDATA / "player.log", maxBytes=1_000_000,
                                                                       backupCount=2, encoding="utf-8")])
    url = f"http://127.0.0.1:{PORT}/"
    if port_in_use(PORT):
        log.info("Player läuft schon – nur ein Fenster öffnen")
        if not args.headless:
            open_window(url)
        return 0
    # Server auf diesem PC installiert und noch nichts gewählt: den nehmen
    if not player.server and "server" in winenv.install_conf().get("components", ["server"]):
        player.set_server(f"127.0.0.1:{SERVER_PORT}")

    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_config=None)
    player.server_obj = uvicorn.Server(config)
    thread = threading.Thread(target=player.server_obj.run, daemon=True)
    thread.start()
    for _ in range(50):
        if port_in_use(PORT):
            break
        time.sleep(0.1)
    if args.headless:
        thread.join()
        return 0
    player.browser = open_window(url)
    if player.browser:
        player.browser.wait()
        player.server_obj.should_exit = True
    thread.join(10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
