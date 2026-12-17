"""RetroHub HTTP-API, WebSocket und statische Oberflächen."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, plat, retroarch
from .auth import COOKIE, SESSION_DAYS, Auth
from .config import DATA_DIR, WEB_DIR, Settings
from .controllers import ControllerRegistry, PairingWindow, norm_addr, registry_path
from .covers import Covers
from .homeassistant import HomeAssistantLink
from .events import EventHub
from .inputlink import InputLink
from .library import Library
from .overlay import Overlay
from .wake import FireTvWake
from .session import SessionManager, apply_output, chromium_binary, runtime_dir
from .sunshine import Sunshine, SunshineError
from .systems import BY_ID, SYSTEMS

log = logging.getLogger("retrohub.api")

settings = Settings()
events = EventHub()
library = Library(DATA_DIR / "library.db", settings)
covers = Covers(settings, library)
session = SessionManager(settings, library, events, DATA_DIR / "logs")
sunshine = Sunshine(settings)
inputlink = InputLink(events)
registry = ControllerRegistry(registry_path(DATA_DIR), settings)
pairing = PairingWindow(inputlink, events)
overlay = Overlay(session, inputlink, events, settings, has_viewer=lambda: _tv_clients > 0)
wake = FireTvWake(settings)


async def _ha_command(cmd: str) -> None:
    """Tasten aus Home Assistant."""
    log.info("Home Assistant: %s", cmd)
    if cmd == "stop" and session.state == "playing":
        await session.stop_game()
    elif cmd == "pairing":
        if inputlink.status.get("online"):
            await pairing.open()
    elif cmd == "wake":
        await wake.wake("Home Assistant", force=True)


ha = HomeAssistantLink(settings, _ha_command)
# Akku-Warnung im Fernseher: Controller, die schon gewarnt wurden (erst über 25 % wieder scharf)
_battery_warned: set[str] = set()
_connected_before: set[str] | None = None
BATTERY_WARN, BATTERY_REARM = 15, 25
# Akku-Warnung an Home Assistant: gewarnt seit (Adresse -> Zeit). Wieder scharf, wenn er ausgeht, lädt
# oder 10 Punkte über der Schwelle liegt – höchstens alle 5 Minuten, falls die Verbindung kurz abreißt.
_ha_armed: dict[str, bool] = {}
_ha_alerted_at: dict[str, float] = {}
HA_ALERT_PAUSE = 300
ADMIN_TOKEN = os.environ.get("RETROHUB_ADMIN_TOKEN", "")
auth = Auth()
REPO = os.environ.get("RETROHUB_REPO", "Acey-yo/RetroHub")
DOWNLOAD_DIR = DATA_DIR / "download"
DOWNLOADS = {
    "retrohub-tv.apk": "Fire-TV-App (Moonlight eingebaut)",
    "retrohub-esp32-olimex-poe.bin": "ESP32-Firmware Olimex ESP32-POE",
    "retrohub-esp32-wt32-eth01.bin": "ESP32-Firmware WT32-ETH01",
    "retrohub-esp32-wifi.bin": "ESP32-Firmware WLAN (jedes ESP32-Board)",
}
# Firmware allein (ohne Bootloader) – holen sich die ESP32 beim Update übers Netzwerk
FIRMWARE_APPS = ("retrohub-esp32-olimex-poe-app.bin", "retrohub-esp32-wt32-eth01-app.bin", "retrohub-esp32-wifi-app.bin")
_fw_cache: dict[str, tuple[float, str | None]] = {}


def _app_version(p: Path) -> str | None:
    """Versionsnummer aus dem App-Abbild (esp_app_desc_t ab Byte 32)."""
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return None
    cached = _fw_cache.get(str(p))
    if cached and cached[0] == mtime:
        return cached[1]
    version = None
    try:
        with p.open("rb") as fh:
            head = fh.read(96)
        if len(head) >= 80 and int.from_bytes(head[32:36], "little") == 0xABCD5432:
            version = head[48:80].split(b"\0", 1)[0].decode("ascii", "ignore") or None
    except OSError:
        pass
    _fw_cache[str(p)] = (mtime, version)
    return version


def _firmware_latest() -> str | None:
    versions = [v for v in (_app_version(DOWNLOAD_DIR / f) for f in FIRMWARE_APPS) if v]
    return max(versions, key=_version_tuple) if versions else None


def _version_tuple(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in v.split(".")[:3])
    except ValueError:
        return (0,)


# ---------------------------------------------------------------- Hilfen
def require_admin(request: Request, x_retrohub_token: str | None = Header(default=None),
                  token: str | None = Query(default=None)):
    """Angemeldet (Sitzungs-Cookie) – oder noch kein Passwort gesetzt: dann wie früher das Token,
    und ganz ohne Token und Passwort ist die Oberfläche offen, bis ein Passwort festgelegt ist."""
    if auth.valid(request.cookies.get(COOKIE)):
        return
    if not auth.has_password():
        if not ADMIN_TOKEN or (x_retrohub_token or token) == ADMIN_TOKEN:
            return
    raise HTTPException(401, "Bitte anmelden")


def _game_or_404(gid: str) -> dict:
    g = library.get(gid)
    if not g:
        raise HTTPException(404, "Spiel nicht gefunden")
    return g


_sunshine_retry: asyncio.Task | None = None


async def _apply_sunshine() -> dict:
    try:
        res = await sunshine.apply(library.systems_summary(), session.stream_active)
    except OSError as exc:
        log.warning("Sunshine-Konfiguration nicht geschrieben: %s", exc)
        res = {"changed": False, "error": str(exc)}
    if res.get("error"):
        _retry_sunshine_later()
    return res


def _retry_sunshine_later() -> None:
    """Sunshine noch nicht da (Windows: der Dienst startet verzögert nach der Anmeldung, oder er startet
    gerade neu) – Apps und Einstellungen im Hintergrund nachtragen, sobald er antwortet."""
    global _sunshine_retry
    if _sunshine_retry and not _sunshine_retry.done():
        return

    async def retry() -> None:
        for _ in range(40):  # gut 10 Minuten
            await asyncio.sleep(15)
            try:
                res = await sunshine.apply(library.systems_summary(), session.stream_active)
            except OSError:
                continue
            if not res.get("error"):
                log.info("Sunshine-Apps und -Einstellungen nachgetragen")
                return

    _sunshine_retry = asyncio.create_task(retry())


async def _session_follower() -> None:
    """Reagiert auf Sitzungswechsel: Menü-Navigation per Controller nur außerhalb von Spielen,
    aufgeschobener Sunshine-Neustart nach Streamende."""
    q = events.subscribe()
    try:
        while True:
            ev = await q.get()
            if ev.get("type") != "session":
                continue
            await inputlink.configure(settings.section("input"), ev.get("state") == "playing")
            await overlay.session_changed(ev.get("state"))
            ha.update_session(session.snapshot())
            if not ev.get("stream_active") and sunshine.restart_pending:
                await sunshine.restart()
    finally:
        events.unsubscribe(q)


async def _refresh_library() -> dict:
    """Ordner neu einlesen, Sunshine-Apps anpassen und fehlende Cover im Hintergrund holen."""
    stats = await asyncio.to_thread(library.scan)
    covers.invalidate()
    await _apply_sunshine()
    events.publish({"type": "library", "stats": stats})
    _start_cover_fetch()
    return stats


def _start_cover_fetch(system: str | None = None) -> bool:
    if covers.fetching:
        return False

    async def run() -> None:
        try:
            res = await covers.fetch_missing(system)
            if res.get("found"):
                events.publish({"type": "covers", **res})
        except Exception as exc:  # noqa: BLE001 – Hintergrundaufgabe darf den Dienst nicht stören
            log.warning("Cover laden fehlgeschlagen: %s", exc)

    asyncio.create_task(run())
    return True


def _on_controller_status(status: dict) -> dict:
    """Jeder Status vom Input-Daemon: Controller-Liste pflegen, neue melden, Akku prüfen, wecken."""
    global _connected_before
    before = set(registry.profiles())
    for c in registry.observe(status):
        name = c.get("model") or "Controller"
        log.info("Neuer Controller gekoppelt: %s (%s)", name, c["bt_addr"])
        events.publish({"type": "controller_new", "bt_addr": c["bt_addr"], "name": name})
    if set(registry.profiles()) != before:
        asyncio.create_task(inputlink.set_profiles(registry.profiles()))
    items = registry.list()
    connected = {c["bt_addr"] for c in items if c["connected"]}
    # Controller eingeschaltet, keine App offen -> Fire TV wecken (nicht beim Start des Servers).
    # Auch wenn noch ein Spiel läuft: dann wurde der Fire TV mitten im Spiel ausgeschaltet.
    if _connected_before is not None and connected - _connected_before and _tv_clients == 0:
        asyncio.create_task(wake.wake("Controller eingeschaltet"))
    _connected_before = connected if status.get("online") else _connected_before
    try:
        alert_at = max(0, min(100, int(settings.get("homeassistant", "battery_alert", 10) or 0)))
    except (TypeError, ValueError):
        alert_at = 10
    now = time.time()
    for c in items:
        bat, addr = c["battery"], c["bt_addr"]
        cable = c.get("charge") in ("charging", "full")
        if not c["connected"] or bat is None or cable or bat >= BATTERY_REARM:
            _battery_warned.discard(addr)
        elif bat <= BATTERY_WARN and addr not in _battery_warned:
            _battery_warned.add(addr)
            log.info("Akku fast leer: %s (%d %%)", c["name"], bat)
            events.publish({"type": "battery_low", "bt_addr": addr, "name": c["name"],
                            "battery": bat, "pad": c["pad"]})
        # Home Assistant: auch gleich beim Einschalten, wenn er schon fast leer ist
        if not c["connected"] or cable or (bat is not None and bat > alert_at + 10):
            _ha_armed[addr] = True
        elif alert_at and bat is not None and bat <= alert_at and _ha_armed.get(addr, True) \
                and now - _ha_alerted_at.get(addr, 0.0) >= HA_ALERT_PAUSE:
            _ha_armed[addr] = False
            _ha_alerted_at[addr] = now
            log.info("Akku-Warnung an Home Assistant: %s (%d %%)", c["name"], bat)
            ha.battery_alert(c)
    ha.update_controllers(items)
    return {"list": items, "pairing": pairing.snapshot()}


_short_port: asyncio.AbstractServer | None = None


async def _start_short_port() -> None:
    """Port 80 leitet auf RetroHub um: Am Fire TV reicht dann „<ip>/app“ statt „<ip>:8787/app“.
    Braucht im Container net.ipv4.ip_unprivileged_port_start=80 (setzt der Installer)."""
    global _short_port
    port = int(os.environ.get("RETROHUB_SHORT_PORT", "80") or 0)
    target = int(os.environ.get("RETROHUB_HTTP_PORT", "8787"))
    if not port or port == target:
        return

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            lines = head.decode("latin-1").split("\r\n")
            parts = lines[0].split(" ")
            path = parts[1] if len(parts) > 1 and parts[1].startswith("/") else "/"
            host = next((ln.split(":", 1)[1].strip() for ln in lines[1:] if ln.lower().startswith("host:")), "")
            host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
            if not host:
                host = writer.get_extra_info("sockname")[0]
            loc = f"http://{host}:{target}{path}"
            writer.write((f"HTTP/1.1 302 Found\r\nLocation: {loc}\r\nContent-Length: 0\r\n"
                          "Connection: close\r\n\r\n").encode("latin-1"))
            await writer.drain()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, OSError):
            pass
        finally:
            writer.close()

    try:
        _short_port = await asyncio.start_server(handle, "0.0.0.0", port)
        log.info("Kurze Adresse aktiv: Port %d leitet auf %d um", port, target)
    except OSError as exc:
        log.info("Port %d nicht verfügbar (%s) – App-Adresse bleibt <ip>:%d/app", port, exc, target)


async def _on_home_tap(msg: dict) -> None:
    await overlay.home_tap(msg.get("pad"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    inputlink.on_status = _on_controller_status
    inputlink.on_home_tap = _on_home_tap
    ha.start(asyncio.get_running_loop())
    ha.update_session(session.snapshot())
    ha.update_controllers(registry.list())
    inputlink.start()
    await inputlink.set_profiles(registry.profiles())
    await inputlink.configure(settings.section("input"), False)
    await apply_output(settings, DATA_DIR)
    follower = asyncio.create_task(_session_follower())
    await _start_short_port()
    # Beim Start neu einlesen (schnell): neue Titelregeln greifen sofort, fehlende Cover kommen nach
    if library.count() == 0:
        await asyncio.to_thread(library.scan)
        asyncio.create_task(_apply_sunshine())
        _start_cover_fetch()
    else:
        asyncio.create_task(_refresh_library())
    yield
    follower.cancel()
    if _short_port:
        _short_port.close()
    ha.stop()
    await inputlink.stop()
    if session.stream_active:
        await session.stream_stop("RetroHub wird beendet")


app = FastAPI(title="RetroHub", version=__version__, lifespan=lifespan)


# ---------------------------------------------------------------- Modelle
class LaunchBody(BaseModel):
    game_id: str
    mode: str = "app"  # app | stream


class StreamBody(BaseModel):
    system: str | None = None


class FavoriteBody(BaseModel):
    favorite: bool


class PairBody(BaseModel):
    pin: str
    name: str = "Fernseher"


class UnpairBody(BaseModel):
    uuid: str


class Esp32Cmd(BaseModel):
    action: str  # allow_new | deny_new | forget | reboot | disconnect | ota
    index: int | None = None


class RumbleBody(BaseModel):
    pad: int


class PairingBody(BaseModel):
    open: bool = True
    seconds: int | None = None


class ControllerBody(BaseModel):
    name: str | None = None
    profile: dict | None = None
    reset_profile: bool = False
    slot: int | None = None      # 0 = automatisch, 1..4 = fester Spieler
    set_slot: bool = False


class ControllerRumbleBody(BaseModel):
    rumble: int | None = None


class OverlayBody(BaseModel):
    action: str
    slot: int | None = None


class TvPairBody(BaseModel):
    pin: str
    name: str = "Fire TV"


# ---------------------------------------------------------------- Öffentlich (Couch / TV-App)
@app.get("/api/info")
async def info():
    g = settings.section("general")
    return {
        "name": g["server_name"], "version": __version__,
        "moonlight": {"pc_name": g["moonlight_pc_name"], "app_name": g["moonlight_app_name"]},
        "admin_protected": bool(ADMIN_TOKEN) or auth.has_password(), "hostname": socket.gethostname(),
        "short_port": _short_port is not None,
        "sunshine_port": 47989, "auto_pair": bool(settings.get("stream", "auto_pair")),
        "session": session.snapshot(), "platform": "windows" if plat.WINDOWS else "linux",
    }


@app.get("/api/systems")
async def systems(all: bool = False):
    items = library.systems_summary()
    return [s for s in items if all or (s["enabled"] and s["games"] > 0)]


@app.get("/api/home")
async def home():
    return {
        "systems": [s for s in library.systems_summary() if s["enabled"] and s["games"] > 0],
        "recent": library.recent(12),
        "favorites": library.games(favorites=True, limit=24),
        "session": session.snapshot(),
    }


@app.get("/api/games")
async def games(system: str | None = None, q: str | None = None, favorites: bool = False):
    if system and system not in BY_ID:
        raise HTTPException(404, "Unbekanntes System")
    return library.games(system=system, q=q, favorites=favorites)


@app.get("/api/games/{gid}")
async def game(gid: str):
    g = _game_or_404(gid)
    out = library.public(g)
    out["has_cover"] = covers.cover_path(g) is not None
    out["has_snap"] = covers.snap_path(g) is not None
    out["system_name"] = BY_ID[g["system"]].name
    return out


async def _image_response(p: Path | None, w: int | None = None, versioned: bool = False) -> FileResponse:
    if not p:
        raise HTTPException(404, "Kein Bild")
    media = None
    if w:
        try:
            p, media = await asyncio.to_thread(covers.thumbnail, p, w)
        except (OSError, ValueError) as exc:  # kaputtes Bild -> Original ausliefern
            log.warning("Vorschaubild für %s nicht möglich: %s", p, exc)
    # Mit ?v=<Version> ändert sich die Adresse, sobald sich das Bild ändert -> lange cachebar
    cache = "public, max-age=31536000, immutable" if versioned else "public, max-age=86400"
    return FileResponse(p, media_type=media or None, headers={"Cache-Control": cache})


@app.get("/api/games/{gid}/cover")
async def game_cover(gid: str, w: int | None = Query(default=None, ge=32, le=1024), v: str | None = None):
    return await _image_response(covers.cover_path(_game_or_404(gid)), w, bool(v))


@app.get("/api/games/{gid}/snap")
async def game_snap(gid: str, w: int | None = Query(default=None, ge=32, le=1024), v: str | None = None):
    return await _image_response(covers.snap_path(_game_or_404(gid)), w, bool(v))


@app.get("/api/games/{gid}/backdrop")
async def game_backdrop(gid: str, v: str | None = None):
    """Weichgezeichneter Hintergrund: Screenshot, sonst Cover."""
    g = _game_or_404(gid)
    src = covers.snap_path(g) or covers.cover_path(g)
    if not src:
        raise HTTPException(404, "Kein Bild")
    try:
        p = await asyncio.to_thread(covers.backdrop, src)
    except (OSError, ValueError, ImportError) as exc:
        log.warning("Hintergrund für %s nicht möglich: %s", gid, exc)
        raise HTTPException(404, "Kein Bild")
    cache = "public, max-age=31536000, immutable" if v else "public, max-age=86400"
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": cache})


# ---------------------------------------------------------------- TV-App (native Oberfläche)
def _tv_library() -> dict:
    rows = library.all_rows()
    versions = covers.versions(rows)
    snaps = covers.snap_versions()
    systems_out = [{k: s[k] for k in ("id", "name", "short", "maker", "year", "colors", "games")}
                   for s in library.systems_summary() if s["enabled"] and s["games"] > 0]
    enabled = {s["id"] for s in systems_out}
    games_out = []
    for r in rows:
        if r["system"] not in enabled:
            continue
        games_out.append({
            "id": r["id"], "s": r["system"], "t": r["title"], "k": r["sort"],
            "f": 1 if r["favorite"] else 0, "lp": int(r["last_played"] or 0), "n": r["play_count"] or 0,
            "y": (r["year"] or "")[:4], "g": r["genre"] or "", "p": r["players"] or "",
            "d": r["developer"] or "", "c": versions.get(r["id"], 0),
            "sn": snaps.get(r["id"], 0), "pt": int(r["playtime"] or 0),
        })
    return {"version": __version__, "systems": systems_out, "games": games_out}


@app.get("/api/tv/library")
async def tv_library():
    """Ganze Bibliothek in einem Rutsch, kompakt – die App sortiert, sucht und filtert selbst."""
    data = await asyncio.to_thread(_tv_library)
    data["session"] = session.snapshot()
    return data


def _is_home_network(request: Request) -> bool:
    try:
        ip = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


@app.post("/api/tv/pair")
async def tv_pair(body: TvPairBody, request: Request):
    """Automatisches Koppeln der RetroHub-App mit Sunshine: Die App startet das Koppeln mit einer
    selbst erzeugten PIN und schickt dieselbe PIN hierher – RetroHub trägt sie in Sunshine ein.
    Nur aus dem Heimnetz und nur, solange es in den Einstellungen erlaubt ist."""
    if not settings.get("stream", "auto_pair"):
        raise HTTPException(403, "Automatisches Koppeln ist in den Einstellungen ausgeschaltet.")
    if not _is_home_network(request):
        raise HTTPException(403, "Koppeln nur aus dem Heimnetz möglich.")
    name = (body.name or "Fire TV").strip()[:40] or "Fire TV"
    last = "Sunshine hat keine Kopplungsanfrage erhalten."
    # Die Anfrage der App erreicht Sunshine erst kurz nach diesem Aufruf -> ein paar Sekunden wiederholen
    for _ in range(24):
        try:
            if await sunshine.pair(body.pin, name):
                log.info("TV-App %s automatisch gekoppelt (%s)", name, request.client.host if request.client else "?")
                return {"ok": True}
        except SunshineError as exc:
            last = str(exc)
        await asyncio.sleep(0.5)
    raise HTTPException(504, last)


@app.post("/api/games/{gid}/favorite")
async def favorite(gid: str, body: FavoriteBody):
    _game_or_404(gid)
    library.set_favorite(gid, body.favorite)
    return {"ok": True}


@app.post("/api/launch")
async def launch(body: LaunchBody):
    if body.mode not in ("app", "stream"):
        raise HTTPException(400, "mode muss 'app' oder 'stream' sein")
    try:
        return await session.request_launch(body.game_id, body.mode)
    except KeyError:
        raise HTTPException(404, "Spiel nicht gefunden")
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc))


@app.get("/api/session")
async def get_session():
    return session.snapshot()


@app.post("/api/session/stop-game")
async def stop_game():
    await session.stop_game()
    return session.snapshot()


@app.post("/api/stream/start")
async def stream_start(body: StreamBody):
    if body.system and body.system not in BY_ID:
        raise HTTPException(404, "Unbekanntes System")
    return await session.stream_start(body.system)


@app.post("/api/stream/stop")
async def stream_stop():
    return await session.stream_stop("angefordert")


@app.get("/api/stream/wait")
async def stream_wait(timeout: float = 25):
    """Long-Poll für retrohub-session: kehrt zurück, sobald sich die Sitzung ändert."""
    if session.stream_active:
        await session.wait_change(min(max(timeout, 1), 55))
    return session.snapshot()


_tv_clients = 0


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    global _tv_clients
    await websocket.accept()
    q = events.subscribe()
    tv = websocket.query_params.get("client") == "tv"
    if tv:
        _tv_clients += 1
    try:
        await websocket.send_json({"type": "session", **session.snapshot()})
        await websocket.send_json({"type": "controllers", **inputlink.status, "list": registry.list(),
                                   "pairing": pairing.snapshot()})
        if overlay.open:
            await websocket.send_json({"type": "overlay", **overlay.snapshot()})
        while True:
            ev = await q.get()
            await websocket.send_json(ev)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        events.unsubscribe(q)
        if tv:
            _tv_clients -= 1


# ---------------------------------------------------------------- Admin
admin = [Depends(require_admin)]


@app.get("/api/settings", dependencies=admin)
async def get_settings():
    return settings.public()


@app.put("/api/settings", dependencies=admin)
async def put_settings(patch: dict):
    if "systems" in patch:
        for sid, val in patch["systems"].items():
            if sid not in BY_ID:
                raise HTTPException(400, f"Unbekanntes System {sid}")
            if "core" in val and val["core"] not in [c.id for c in BY_ID[sid].cores]:
                raise HTTPException(400, f"Unbekannter Core {val['core']}")
    data = settings.update(patch)
    if "homeassistant" in patch:
        ha.configure()
    await inputlink.set_profiles(registry.profiles())  # Standard-Totzone kann sich geändert haben
    await inputlink.configure(data["input"], session.state == "playing")
    if "stream" in patch:
        await apply_output(settings, DATA_DIR)
    result = await _apply_sunshine()
    return {"settings": settings.public(), "sunshine": result}


@app.post("/api/library/scan", dependencies=admin)
async def scan():
    return await _refresh_library()


@app.post("/api/library/covers", dependencies=admin)
async def fetch_covers(system: str | None = None):
    if not _start_cover_fetch(system):
        return {"status": "läuft", **covers.progress}
    return {"status": "gestartet"}


@app.get("/api/library/status", dependencies=admin)
async def library_status():
    return {"scanning": library.scanning, "last_scan": library.last_scan, "stats": library.last_scan_stats,
            "covers": {"running": covers.fetching, **covers.progress}, "games": library.count(),
            "roms_path": settings.get("paths", "roms")}


@app.post("/api/library/upload", dependencies=admin)
async def upload_rom(system: str, file: UploadFile = File(...)):
    sysdef = BY_ID.get(system)
    if not sysdef:
        raise HTTPException(404, "Unbekanntes System")
    name = Path(file.filename or "").name
    if not name or Path(name).suffix.lower() not in sysdef.extensions + (".bin", ".cue"):
        raise HTTPException(400, f"Dateityp passt nicht zu {sysdef.name}")
    folders = library.system_folders().get(system)
    target_dir = folders[0] if folders else Path(settings.get("paths", "roms")) / sysdef.folders[0]
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / name
    with dest.open("wb") as fh:
        while chunk := await file.read(1 << 20):
            fh.write(chunk)
    stats = await _refresh_library()
    return {"saved": str(dest), "scan": stats}


@app.post("/api/games/{gid}/cover", dependencies=admin)
async def upload_cover(gid: str, file: UploadFile = File(...)):
    _game_or_404(gid)
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(413, "Bild zu groß")
    p = await covers.save_upload(gid, data, Path(file.filename or "x.png").suffix)
    events.publish({"type": "covers", "game": gid})
    return {"saved": str(p)}


class CoverPickBody(BaseModel):
    kind: str = "Named_Boxarts"
    name: str


@app.get("/api/covers/missing", dependencies=admin)
async def covers_missing():
    """Spiele ohne Cover – zum gezielten Nachbessern in den Einstellungen."""
    return await asyncio.to_thread(covers.missing)


@app.get("/api/games/{gid}/cover/suggest", dependencies=admin)
async def cover_suggest(gid: str, q: str | None = None):
    _game_or_404(gid)
    return await covers.suggest(gid, (q or "").strip() or None)


@app.get("/api/covers/preview", dependencies=admin)
async def cover_preview(system: str, kind: str, name: str):
    p = await covers.preview(system, kind, name)
    if not p:
        raise HTTPException(404, "Bild nicht gefunden")
    return await _image_response(p, 240, True)


@app.post("/api/games/{gid}/cover/pick", dependencies=admin)
async def cover_pick(gid: str, body: CoverPickBody):
    _game_or_404(gid)
    if not await covers.pick(gid, body.kind, body.name):
        raise HTTPException(502, "Bild konnte nicht geladen werden")
    events.publish({"type": "covers", "game": gid})
    return {"ok": True}


@app.get("/api/share", dependencies=admin)
async def share(request: Request):
    """Netzwerkordner (SMB) zum Kopieren von ROMs, BIOS und ES-DE-Medien."""
    host = request.url.hostname or socket.gethostname()
    if plat.WINDOWS:
        # Windows: Ordner liegt auf diesem PC; freigegeben nur, wenn im Installer gewählt
        name = os.environ.get("RETROHUB_SMB_SHARE", "")
        return {"enabled": bool(name), "platform": "windows", "local": str(plat.root_dir()),
                "windows": f"\\\\{socket.gethostname()}\\{name}", "smb": f"smb://{host}/{name}",
                "user": "", "password": ""}
    pw = os.environ.get("RETROHUB_SMB_PASSWORD", "")
    return {"enabled": bool(pw), "platform": "linux", "local": "",
            "windows": f"\\\\{host}\\retrohub", "smb": f"smb://{host}/retrohub",
            "user": "retrohub", "password": pw}


@app.get("/api/bios", dependencies=admin)
async def bios():
    base = Path(settings.get("paths", "bios"))
    out = []
    for s in SYSTEMS:
        for b in s.bios:
            out.append({"system": s.id, "system_name": s.name, "file": b.file, "required": b.required,
                        "note": b.note, "present": (base / b.file).is_file()})
    return out


@app.get("/api/cores", dependencies=admin)
async def cores():
    installed = retroarch.installed_cores(settings)
    return {"installed": sorted(installed), "path": settings.get("paths", "cores")}


@app.get("/api/sunshine/status", dependencies=admin)
async def sunshine_status():
    return await sunshine.status()


@app.post("/api/sunshine/pair", dependencies=admin)
async def sunshine_pair(body: PairBody):
    try:
        ok = await sunshine.pair(body.pin.strip(), body.name.strip() or "Fernseher")
    except SunshineError as exc:
        raise HTTPException(502, str(exc))
    if not ok:
        raise HTTPException(409, "Pairing fehlgeschlagen – PIN prüfen und in Moonlight erneut starten")
    return {"ok": True}


@app.post("/api/sunshine/unpair", dependencies=admin)
async def sunshine_unpair(body: UnpairBody):
    try:
        return {"ok": await sunshine.unpair(body.uuid)}
    except SunshineError as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/sunshine/apply", dependencies=admin)
async def sunshine_apply():
    return await _apply_sunshine()


@app.get("/api/controllers")
async def controllers():
    return {**inputlink.status, "firmware_latest": _firmware_latest(), "list": registry.list(),
            "pairing": pairing.snapshot()}


def _controllers_overview() -> dict:
    esps = inputlink.status.get("esp32", [])
    return {"online": inputlink.status.get("online", False), "controllers": registry.list(),
            "pairing": pairing.snapshot(), "receivers": sum(1 for e in esps if e.get("online")),
            "receivers_old": sum(1 for e in esps if e.get("online") and e.get("known") is None)}


def _addr_or_404(addr: str) -> str:
    a = norm_addr(addr)
    if not a or not registry.get(a):
        raise HTTPException(404, "Controller nicht gefunden")
    return a


async def _pairing(body: PairingBody) -> dict:
    if body.open and not inputlink.status.get("online"):
        raise HTTPException(503, "Input-Daemon nicht erreichbar")
    return await (pairing.open(body.seconds) if body.open else pairing.close())


async def _controller_update(addr: str, body: ControllerBody) -> dict:
    a = _addr_or_404(addr)
    registry.update(a, name=body.name, profile=body.profile, reset_profile=body.reset_profile)
    if body.set_slot:
        fixed = dict(settings.get("input", "fixed_slots", {}) or {})
        if body.slot and 1 <= body.slot <= 4:
            fixed = {k: v for k, v in fixed.items() if int(v) != body.slot or k == a}
            fixed[a] = body.slot
        else:
            fixed.pop(a, None)
        data = settings.update({"input": {"fixed_slots": fixed}})
        await inputlink.configure(data["input"], session.state == "playing")
    await inputlink.set_profiles(registry.profiles())
    events.publish({"type": "controllers", **inputlink.status, **_on_controller_status(inputlink.status)})
    return next((c for c in registry.list() if c["bt_addr"] == a), {})


async def _controller_remove(addr: str) -> dict:
    a = _addr_or_404(addr)
    await inputlink.send({"cmd": "forget_controller", "bt_addr": a})
    registry.remove(a)
    ha.remove_controller(a)
    fixed = dict(settings.get("input", "fixed_slots", {}) or {})
    if a in fixed:
        fixed.pop(a)
        data = settings.update({"input": {"fixed_slots": fixed}})
        await inputlink.configure(data["input"], session.state == "playing")
    await inputlink.set_profiles(registry.profiles())
    events.publish({"type": "controllers", **inputlink.status, **_on_controller_status(inputlink.status)})
    return {"ok": True}


async def _controller_rumble(addr: str, body: ControllerRumbleBody) -> dict:
    a = _addr_or_404(addr)
    msg = {"cmd": "rumble_test", "bt_addr": a}
    if body.rumble is not None:
        msg["rumble"] = max(0, min(100, body.rumble))
    if not await inputlink.send(msg):
        raise HTTPException(503, "Input-Daemon nicht erreichbar")
    return {"ok": True}


def _home_only(request: Request) -> None:
    if not _is_home_network(request):
        raise HTTPException(403, "Nur aus dem Heimnetz möglich.")


@app.post("/api/controllers/pairing", dependencies=admin)
async def controllers_pairing(body: PairingBody):
    return await _pairing(body)


@app.put("/api/controllers/{addr}", dependencies=admin)
async def controller_update(addr: str, body: ControllerBody):
    return await _controller_update(addr, body)


@app.delete("/api/controllers/{addr}", dependencies=admin)
async def controller_remove(addr: str):
    return await _controller_remove(addr)


@app.post("/api/controllers/{addr}/rumble", dependencies=admin)
async def controller_rumble(addr: str, body: ControllerRumbleBody):
    return await _controller_rumble(addr, body)


# Gleiches für die TV-App (ohne Admin-Token, nur aus dem Heimnetz – wie das Koppeln mit Sunshine)
@app.get("/api/tv/controllers")
async def tv_controllers():
    return _controllers_overview()


@app.post("/api/tv/controllers/pairing")
async def tv_controllers_pairing(body: PairingBody, request: Request):
    _home_only(request)
    return await _pairing(body)


@app.put("/api/tv/controllers/{addr}")
async def tv_controller_update(addr: str, body: ControllerBody, request: Request):
    _home_only(request)
    return await _controller_update(addr, body)


@app.delete("/api/tv/controllers/{addr}")
async def tv_controller_remove(addr: str, request: Request):
    _home_only(request)
    return await _controller_remove(addr)


@app.post("/api/tv/controllers/{addr}/rumble")
async def tv_controller_rumble(addr: str, body: ControllerRumbleBody, request: Request):
    _home_only(request)
    return await _controller_rumble(addr, body)


# ---------------------------------------------------------------- Anmeldung
class LoginBody(BaseModel):
    password: str


class SetupBody(BaseModel):
    password: str
    token: str | None = None


class PasswordBody(BaseModel):
    current: str
    new: str


def _login_response(data: dict) -> JSONResponse:
    res = JSONResponse(data)
    res.set_cookie(COOKIE, auth.new_session(), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/")
    return res


@app.get("/api/auth")
async def auth_status(request: Request):
    has = auth.has_password()
    return {"password_set": has, "logged_in": auth.valid(request.cookies.get(COOKIE)),
            "needs_token": not has and bool(ADMIN_TOKEN), "open": not has and not ADMIN_TOKEN}


@app.post("/api/auth/login")
async def auth_login(body: LoginBody, request: Request):
    ip = request.client.host if request.client else "?"
    if auth.blocked(ip):
        raise HTTPException(429, "Zu viele Versuche – eine Minute warten.")
    if not auth.has_password():
        raise HTTPException(409, "Noch kein Passwort festgelegt.")
    if not await asyncio.to_thread(auth.verify, body.password):
        auth.failed(ip)
        await asyncio.sleep(0.6)
        raise HTTPException(403, "Passwort falsch.")
    auth.succeeded(ip)
    return _login_response({"ok": True})


@app.post("/api/auth/setup")
async def auth_setup(body: SetupBody):
    """Erstes Passwort festlegen. Gab es bisher ein Admin-Token, muss es einmal mitkommen."""
    if auth.has_password():
        raise HTTPException(409, "Es ist schon ein Passwort festgelegt.")
    if ADMIN_TOKEN and (body.token or "").strip() != ADMIN_TOKEN:
        raise HTTPException(403, "Das Admin-Token stimmt nicht.")
    try:
        await asyncio.to_thread(auth.set_password, body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    log.info("Passwort für die Weboberfläche festgelegt")
    return _login_response({"ok": True})


@app.post("/api/auth/logout")
async def auth_logout(request: Request):
    auth.drop(request.cookies.get(COOKIE))
    res = JSONResponse({"ok": True})
    res.delete_cookie(COOKIE, path="/")
    return res


@app.post("/api/auth/password", dependencies=admin)
async def auth_password(body: PasswordBody, request: Request):
    if auth.has_password() and not await asyncio.to_thread(auth.verify, body.current):
        await asyncio.sleep(0.6)
        raise HTTPException(403, "Das bisherige Passwort stimmt nicht.")
    try:
        await asyncio.to_thread(auth.set_password, body.new)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _login_response({"ok": True})


@app.get("/api/integrations", dependencies=admin)
async def integrations():
    """Zustand von Home Assistant (MQTT) und Fire-TV-Wecken für die Weboberfläche."""
    return {"homeassistant": ha.status(), "wake": wake.snapshot()}


@app.post("/api/wake/test", dependencies=admin)
async def wake_test():
    return await wake.wake("Test", force=True)


@app.get("/api/tv/overlay")
async def tv_overlay_state():
    return overlay.snapshot()


@app.post("/api/tv/overlay")
async def tv_overlay(body: OverlayBody):
    return await overlay.action(body.action, body.slot)


@app.get("/api/tv/overlay/states/{slot}/thumb")
async def tv_overlay_thumb(slot: int, v: str | None = None):
    """Vorschaubild eines Spielstands des laufenden Spiels."""
    return await _image_response(overlay.thumb_path(slot), None, bool(v))


@app.post("/api/esp32/{esp_id}/cmd", dependencies=admin)
async def esp32_cmd(esp_id: str, body: Esp32Cmd):
    if body.action not in ("allow_new", "deny_new", "forget", "reboot", "disconnect", "ota"):
        raise HTTPException(400, "Unbekannte Aktion")
    if body.action == "ota" and not _firmware_latest():
        raise HTTPException(409, f"Keine Firmware-Datei auf dem Server – {plat.UPDATE_HINT}.")
    ok = await inputlink.send({"cmd": "esp32", "id": esp_id, "action": body.action, "index": body.index,
                               "port": int(os.environ.get("RETROHUB_HTTP_PORT", "8787"))})
    if not ok:
        raise HTTPException(503, "Input-Daemon nicht erreichbar")
    return {"ok": True}


@app.post("/api/controllers/rumble", dependencies=admin)
async def rumble(body: RumbleBody):
    ok = await inputlink.send({"cmd": "rumble_test", "pad": body.pad})
    if not ok:
        raise HTTPException(503, "Input-Daemon nicht erreichbar")
    return {"ok": True}


LOG_SOURCES = {
    "retrohub": ["journalctl", "--user", "-u", "retrohub.service"],
    "sunshine": ["journalctl", "--user", "-u", "retrohub-sunshine.service"],
    "sway": ["journalctl", "--user", "-u", "retrohub-sway.service"],
    "inputd": ["journalctl", "-u", "retrohub-inputd.service"],
}


def _log_file(source: str) -> Path | None:
    """Logs, die als Datei vorliegen (RetroArch, Launcher; unter Windows alle)."""
    if source == "retroarch" and plat.WINDOWS:
        return DATA_DIR / "logs" / "retroarch" / "retroarch.log"  # schreibt RetroArch selbst
    if source in ("retroarch", "launcher"):
        return DATA_DIR / "logs" / f"{source}.log"
    if plat.WINDOWS:
        from .sunshine import SUNSHINE_DIR
        return {"retrohub": DATA_DIR / "logs" / "retrohub.log", "inputd": DATA_DIR / "logs" / "inputd.log",
                "sunshine": SUNSHINE_DIR / "sunshine.log"}.get(source)
    return None


@app.get("/api/logs", dependencies=admin)
async def logs(source: str = "retrohub", lines: int = 200):
    lines = max(10, min(lines, 2000))
    p = _log_file(source)
    if p is not None:
        try:
            with p.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 400_000))
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            text = ""
        return {"source": source, "text": "\n".join(text.splitlines()[-lines:])}
    cmd = LOG_SOURCES.get(source)
    if not cmd:
        raise HTTPException(400, "Unbekannte Quelle")
    try:
        res = await asyncio.to_thread(subprocess.run, cmd + ["-n", str(lines), "--no-pager", "-o", "short-iso"],
                                      capture_output=True, text=True, timeout=10)
        return {"source": source, "text": res.stdout or res.stderr}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"source": source, "text": f"Logs nicht lesbar: {exc}"}


@app.get("/api/diagnostics", dependencies=admin)
async def diagnostics():
    st = settings.section("stream")
    paths = settings.section("paths")
    rt = runtime_dir()
    common = [
        ("RetroArch", retroarch.find_retroarch() is not None, retroarch.find_retroarch() or "nicht gefunden"),
        ("Browser (Launcher im Stream)", chromium_binary() is not None, chromium_binary() or "nicht gefunden"),
        ("Cores installiert", bool(retroarch.installed_cores(settings)), f"{len(retroarch.installed_cores(settings))} Cores"),
        ("ROM-Ordner", Path(paths["roms"]).is_dir(), paths["roms"]),
        ("BIOS-Ordner", Path(paths["bios"]).is_dir(), paths["bios"]),
        ("Input-Daemon", inputlink.status.get("online", False), "retrohub-inputd"),
    ]
    if plat.WINDOWS:
        drv = inputlink.status.get("driver") or {}
        checks = common + [("ViGEmBus (virtuelle Controller)", bool(drv.get("ok")),
                            drv.get("detail") or ("bereit" if drv.get("ok") else "Input-Daemon meldet sich nicht"))]
    else:
        checks = [
            ("Grafik (Render-Node)", Path(st["render_device"]).exists(), st["render_device"]),
            ("/dev/uinput", Path("/dev/uinput").exists(), "virtuelle Gamepads"),
        ] + common + [("Sway-Sitzung", any(rt.glob("wayland-*")), str(rt))]
    sun = await sunshine.status()
    checks.append(("Sunshine", sun.get("online", False), sun.get("version") or sun.get("error", "")))
    vainfo = None if plat.WINDOWS else shutil.which("vainfo")
    if vainfo:
        try:
            res = await asyncio.to_thread(subprocess.run, [vainfo, "--display", "drm", "--device", st["render_device"]],
                                          capture_output=True, text=True, timeout=10)
            enc = [l.strip() for l in res.stdout.splitlines() if "EncSlice" in l]
            checks.append(("Hardware-Encoder (VA-API)", bool(enc), ", ".join(e.split(":")[0] for e in enc) or "keiner gefunden"))
        except (OSError, subprocess.TimeoutExpired):
            pass
    return [{"name": n, "ok": bool(ok), "detail": d} for n, ok, d in checks]


# ---------------------------------------------------------------- Downloads
def _flasher_url() -> str:
    owner, _, name = REPO.partition("/")
    return f"https://{owner.lower()}.github.io/{name}/"


@app.get("/api/downloads")
async def downloads():
    files = []
    for name, label in DOWNLOADS.items():
        p = DOWNLOAD_DIR / name
        files.append({"name": name, "label": label, "available": p.is_file(),
                      "size": p.stat().st_size if p.is_file() else 0, "url": f"/download/{name}"})
    return {"files": files, "repo": REPO, "releases": f"https://github.com/{REPO}/releases/latest",
            "flasher": _flasher_url()}


@app.api_route("/download/{name}", methods=["GET", "HEAD"])  # Downloader fragt erst per HEAD
async def download(name: str):
    p = DOWNLOAD_DIR / name
    if (name not in DOWNLOADS and name not in FIRMWARE_APPS) or not p.is_file():
        raise HTTPException(404, f"Datei nicht vorhanden – {plat.UPDATE_HINT}")
    media = "application/vnd.android.package-archive" if name.endswith(".apk") else "application/octet-stream"
    return FileResponse(p, media_type=media, filename=name)


@app.api_route("/app.apk", methods=["GET", "HEAD"])
async def app_apk():
    """Kürzeste sichere Adresse für Downloader: <ip>/app.apk – endet auf .apk, liefert die Datei direkt."""
    p = DOWNLOAD_DIR / "retrohub-tv.apk"
    if not p.is_file():
        raise HTTPException(404, f"Datei nicht vorhanden – {plat.UPDATE_HINT}")
    return FileResponse(p, media_type="application/vnd.android.package-archive", filename="retrohub-tv.apk")


@app.api_route("/app", methods=["GET", "HEAD"])
async def app_download():
    """Kurze Adresse für die Downloader-App auf dem Fire TV: <ip>:8787/app"""
    p = DOWNLOAD_DIR / "retrohub-tv.apk"
    if p.is_file():
        # Downloader erkennt Dateien am sichersten an einer Adresse, die auf .apk endet
        return RedirectResponse("/download/retrohub-tv.apk", status_code=302)
    return HTMLResponse(
        "<h1>RetroHub-App noch nicht vorhanden</h1>"
        f"<p>{plat.UPDATE_HINT[0].upper() + plat.UPDATE_HINT[1:]} oder die APK von "
        f"<a href='https://github.com/{REPO}/releases/latest'>GitHub</a> laden.</p>", status_code=404)


# ---------------------------------------------------------------- Statische Oberflächen
@app.get("/")
async def root():
    return RedirectResponse("/admin/")


for _name in ("admin", "couch", "shared"):
    _dir = WEB_DIR / _name
    if _dir.is_dir():
        app.mount(f"/{_name}", StaticFiles(directory=_dir, html=True), name=_name)


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception):
    """Unerwarteter Fehler: Grund mitschicken, damit Oberfläche und App mehr zeigen als „Internal Server Error“."""
    # (den Traceback schreibt uvicorn ohnehin ins Log)
    msg = str(exc) or exc.__class__.__name__
    if isinstance(exc, PermissionError):
        msg = f"Kein Zugriff: {exc.filename or msg} – RetroHub-Installer erneut ausführen"
    return JSONResponse({"detail": f"Interner Fehler: {msg}"}, status_code=500)


@app.exception_handler(SunshineError)
async def sunshine_error(_: Request, exc: SunshineError):
    return JSONResponse({"detail": str(exc)}, status_code=502)
