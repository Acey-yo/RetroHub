#!/usr/bin/env python3
"""RetroHub Input-Daemon

Empfängt Controller-Daten der ESP32-Bluetooth-Empfänger per UDP und gibt sie als
virtuelle Xbox-360-kompatible Gamepads aus (Linux: uinput, Windows: ViGEmBus). Rumble der
Spiele geht zurück an den ESP32, Spieler-LEDs werden gesetzt. Außerhalb von Spielen erzeugt
der Daemon Navigations-Events für die Couch-Oberfläche (TV-App).

Linux: läuft als root (Zugriff auf /dev/uinput), Steuerung über Unix-Socket.
Windows: läuft als angemeldeter Benutzer, Steuerung über TCP 127.0.0.1:48201.
Beides JSON-Zeilen. Protokoll: siehe docs/PROTOKOLL.md
"""
from __future__ import annotations

import argparse
import asyncio
from collections import deque
import json
import logging
import os
import socket
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("retrohub.inputd")
WINDOWS = os.name == "nt"

try:
    import grp
except ImportError:  # Windows
    grp = None

try:
    from evdev import AbsInfo, UInput, ecodes as e
except ImportError:  # erlaubt Tests ohne evdev (und Windows)
    UInput = None
    e = None

# Windows: virtuelle Xbox-360-Pads über den ViGEmBus-Treiber (Python-Paket vgamepad)
vg = None
VIGEM_ERROR: str | None = None
if WINDOWS:
    try:
        import vgamepad as vg  # verbindet sich beim Import mit ViGEmBus
    except Exception as exc:  # noqa: BLE001 – Treiber fehlt, DLL fehlt …
        vg = None
        VIGEM_ERROR = str(exc) or exc.__class__.__name__

# ------------------------------------------------------------------ Protokoll
MAGIC = b"RH"
VERSION = 1
T_HELLO, T_STATE, T_INFO, T_HEARTBEAT, T_PONG, T_OTA_STATUS, T_KNOWN = 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07
T_ACK, T_RUMBLE, T_PLAYER, T_CMD, T_PING, T_OTA, T_FORGET_ONE = 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87
CMD_ALLOW_NEW, CMD_FORGET, CMD_DISCONNECT, CMD_REBOOT = 1, 3, 4, 5

HELLO = struct.Struct("<2sBB6s3BBBB24s")       # 40 Bytes
STATE = struct.Struct("<2sBBHBBBBHhhhhHH")     # 24 Bytes
INFO = struct.Struct("<2sBBBBBBH6s32s")        # 48 Bytes
HEARTBEAT = struct.Struct("<2sBB6sIbBBBI")     # 22 Bytes
ACK = struct.Struct("<2sBBHBB")                # 8 Bytes
RUMBLE = struct.Struct("<2sBBBBBBH")           # 10 Bytes
PLAYER = struct.Struct("<2sBBBBBBB")           # 9 Bytes
CMD = struct.Struct("<2sBBBB")                 # 6 Bytes
PING = struct.Struct("<2sBBI")                 # 8 Bytes, Antwort PONG gleich aufgebaut (ab Firmware 1.2)
OTA = struct.Struct("<2sBBHH")                 # 8 Bytes: HTTP-Port des Servers (ab Firmware 1.3)
OTA_STATUS = struct.Struct("<2sBBBBHi")        # 12 Bytes: Zustand, Prozent, HTTP-Status, Fehler
OTA_STATES = {0: "idle", 1: "running", 2: "done", 3: "failed"}
KNOWN = struct.Struct("<2sBBBBH96s")           # 104 Bytes: gekoppelte Controller (ab Firmware 1.4)
FORGET_ONE = struct.Struct("<2sBB6sH")         # 12 Bytes: einen Controller entkoppeln (ab Firmware 1.4)

# Bluepad32-Bitmasken
DPAD_UP, DPAD_DOWN, DPAD_RIGHT, DPAD_LEFT = 1, 2, 4, 8
B_A, B_B, B_X, B_Y, B_L1, B_R1, B_L2, B_R2, B_L3, B_R3 = (1 << i for i in range(10))
M_SYSTEM, M_SELECT, M_START, M_CAPTURE = 1, 2, 4, 8

PLAYER_COLORS = {1: (0, 64, 255), 2: (255, 32, 32), 3: (0, 200, 60), 4: (255, 64, 200)}
FLAG_PAIRING, FLAG_LOCKED = 1, 2

# Bluepad32 controller_type -> lesbarer Name (Auszug)
CONTROLLER_TYPES = {
    0: "Unbekannt", 1: "Generic", 3: "Xbox 360", 4: "Xbox One", 5: "PS3", 6: "PS4 (DualShock 4)",
    7: "Wii", 8: "Apple", 9: "Android", 10: "Switch Pro", 11: "Switch Joy-Con L", 12: "Switch Joy-Con R",
    13: "Switch Joy-Con Paar", 16: "PS5 (DualSense)", 31: "8BitDo", 37: "Xbox Series",
}


# ------------------------------------------------------------------ Virtuelle Pads
class VirtualPad:
    """Xbox-360-ähnliches uinput-Gerät (gleiche Tasten/Achsen wie der xpad-Treiber)."""

    def __init__(self, index: int, on_rumble, dry_run: bool = False):
        self.index = index            # 1..4
        self.on_rumble = on_rumble    # callback(pad_index, weak, strong, ms)
        self.effects: dict[int, tuple[int, int, int]] = {}
        self.ui = None
        self.state: dict = {}
        if dry_run or UInput is None:
            return
        absinfo_stick = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
        absinfo_trig = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
        absinfo_hat = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)
        caps = {
            e.EV_KEY: [e.BTN_A, e.BTN_B, e.BTN_X, e.BTN_Y, e.BTN_TL, e.BTN_TR, e.BTN_SELECT,
                       e.BTN_START, e.BTN_MODE, e.BTN_THUMBL, e.BTN_THUMBR],
            e.EV_ABS: [(e.ABS_X, absinfo_stick), (e.ABS_Y, absinfo_stick), (e.ABS_Z, absinfo_trig),
                       (e.ABS_RX, absinfo_stick), (e.ABS_RY, absinfo_stick), (e.ABS_RZ, absinfo_trig),
                       (e.ABS_HAT0X, absinfo_hat), (e.ABS_HAT0Y, absinfo_hat)],
            e.EV_FF: [e.FF_RUMBLE],
        }
        self.ui = UInput(caps, name="RetroHub Pad", vendor=0x045E, product=0x028E, version=0x0110,
                         bustype=e.BUS_USB, phys=f"retrohub/pad{index}", max_effects=16)
        log.info("Virtuelles Gamepad %d: %s", index, self.ui.device.path if self.ui.device else "?")

    @property
    def fd(self):
        return self.ui.fd if self.ui else None

    def emit(self, st: dict) -> None:
        """st: dict mit Bluepad32-Rohwerten (dpad, buttons, misc, lx, ly, rx, ry, brake, throttle)."""
        self.state = st
        if not self.ui:
            return
        b, m, d = st["buttons"], st["misc"], st["dpad"]
        w = self.ui.write
        for code, pressed in ((e.BTN_A, b & B_A), (e.BTN_B, b & B_B), (e.BTN_X, b & B_X), (e.BTN_Y, b & B_Y),
                              (e.BTN_TL, b & B_L1), (e.BTN_TR, b & B_R1), (e.BTN_THUMBL, b & B_L3),
                              (e.BTN_THUMBR, b & B_R3), (e.BTN_SELECT, m & M_SELECT),
                              (e.BTN_START, m & M_START), (e.BTN_MODE, m & (M_SYSTEM | M_CAPTURE))):
            w(e.EV_KEY, code, 1 if pressed else 0)
        w(e.EV_ABS, e.ABS_X, _stick(st["lx"]))
        w(e.EV_ABS, e.ABS_Y, _stick(st["ly"]))
        w(e.EV_ABS, e.ABS_RX, _stick(st["rx"]))
        w(e.EV_ABS, e.ABS_RY, _stick(st["ry"]))
        lt = st["brake"] >> 2 if st["brake"] else (255 if b & B_L2 else 0)
        rt = st["throttle"] >> 2 if st["throttle"] else (255 if b & B_R2 else 0)
        w(e.EV_ABS, e.ABS_Z, min(255, lt))
        w(e.EV_ABS, e.ABS_RZ, min(255, rt))
        w(e.EV_ABS, e.ABS_HAT0X, (1 if d & DPAD_RIGHT else 0) - (1 if d & DPAD_LEFT else 0))
        w(e.EV_ABS, e.ABS_HAT0Y, (1 if d & DPAD_DOWN else 0) - (1 if d & DPAD_UP else 0))
        self.ui.syn()

    def neutral(self) -> None:
        self.emit(dict(dpad=0, buttons=0, misc=0, lx=0, ly=0, rx=0, ry=0, brake=0, throttle=0))

    def handle_ff(self) -> None:
        """Force-Feedback-Anfragen des Spiels verarbeiten (Upload/Erase/Play)."""
        if not self.ui:
            return
        try:
            events = list(self.ui.read())
        except BlockingIOError:
            return
        for ev in events:
            if ev.type == e.EV_UINPUT:
                if ev.code == e.UI_FF_UPLOAD:
                    up = self.ui.begin_upload(ev.value)
                    up.retval = 0
                    eff = up.effect
                    if eff.type == e.FF_RUMBLE:
                        r = eff.u.ff_rumble_effect
                        self.effects[eff.id] = (r.weak_magnitude >> 8, r.strong_magnitude >> 8,
                                                eff.ff_replay.length or 500)
                    self.ui.end_upload(up)
                elif ev.code == e.UI_FF_ERASE:
                    er = self.ui.begin_erase(ev.value)
                    er.retval = 0
                    self.effects.pop(er.effect_id, None)
                    self.ui.end_erase(er)
            elif ev.type == e.EV_FF and ev.code in self.effects:
                weak, strong, ms = self.effects[ev.code]
                if ev.value:
                    self.on_rumble(self.index, weak, strong, min(ms, 5000))
                else:
                    self.on_rumble(self.index, 0, 0, 0)

    def close(self) -> None:
        if self.ui:
            self.ui.close()

    # Unter Linux gibt es die Pads die ganze Zeit
    def attach(self) -> None:
        pass

    def detach(self) -> None:
        pass

    def tick(self) -> None:
        pass


class WinPad:
    """Windows: virtuelles Xbox-360-Pad über ViGEmBus.

    Anders als unter Linux gibt es das Pad nur, solange ein Controller darauf spielt: Der PC wird
    nebenbei normal benutzt, und vier dauerhaft eingesteckte Phantom-Controller würden Spiele dort
    durcheinanderbringen (XInput kennt höchstens vier Pads)."""

    BUTTONS = ((B_A, 0x1000), (B_B, 0x2000), (B_X, 0x4000), (B_Y, 0x8000), (B_L1, 0x0100), (B_R1, 0x0200),
               (B_L3, 0x0040), (B_R3, 0x0080))
    MISC = ((M_START, 0x0010), (M_SELECT, 0x0020), (M_SYSTEM | M_CAPTURE, 0x0400))
    DPAD = ((DPAD_UP, 0x0001), (DPAD_DOWN, 0x0002), (DPAD_LEFT, 0x0004), (DPAD_RIGHT, 0x0008))
    RUMBLE_MS = 1500     # Xbox-Motoren laufen, bis das Spiel sie stoppt – also regelmäßig auffrischen
    RUMBLE_REFRESH = 1.0

    def __init__(self, index: int, on_rumble, dry_run: bool = False):
        self.index = index
        self.on_rumble = on_rumble
        self.dry_run = dry_run
        self.ui = None
        self.state: dict = {}
        self.error: str | None = None
        self._motors = (0, 0)
        self._sent_at = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None

    fd = None

    def attach(self) -> None:
        if self.ui is not None or self.dry_run or vg is None:
            return
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None
        try:
            pad = vg.VX360Gamepad()
            pad.register_notification(self._notify)
            self.ui = pad
            self.error = None
            log.info("Virtuelles Gamepad %d angeschlossen", self.index)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            log.error("Virtuelles Gamepad %d nicht möglich: %s", self.index, exc)

    def detach(self) -> None:
        if self.ui is None:
            return
        self._set_motors(0, 0)
        try:
            self.ui.unregister_notification()
        except Exception:  # noqa: BLE001
            pass
        self.ui = None  # gibt das Pad bei ViGEmBus frei
        log.info("Virtuelles Gamepad %d entfernt", self.index)

    def emit(self, st: dict) -> None:
        self.state = st
        if self.ui is None:
            return
        b, m, d = st["buttons"], st["misc"], st["dpad"]
        w = 0
        for bit, xb in self.BUTTONS:
            if b & bit:
                w |= xb
        for bit, xb in self.MISC:
            if m & bit:
                w |= xb
        for bit, xb in self.DPAD:
            if d & bit:
                w |= xb
        r = self.ui.report
        r.wButtons = w
        lt = st["brake"] >> 2 if st["brake"] else (255 if b & B_L2 else 0)
        rt = st["throttle"] >> 2 if st["throttle"] else (255 if b & B_R2 else 0)
        r.bLeftTrigger = min(255, lt)
        r.bRightTrigger = min(255, rt)
        # XInput: Y nach oben positiv (Bluepad32/evdev: nach unten)
        r.sThumbLX = _stick(st["lx"])
        r.sThumbLY = _stick(-st["ly"])
        r.sThumbRX = _stick(st["rx"])
        r.sThumbRY = _stick(-st["ry"])
        self.ui.update()

    def neutral(self) -> None:
        self.emit(dict(dpad=0, buttons=0, misc=0, lx=0, ly=0, rx=0, ry=0, brake=0, throttle=0))

    def handle_ff(self) -> None:
        pass

    # ViGEmBus meldet Motor-Werte aus einem eigenen Thread
    def _notify(self, client, target, large_motor, small_motor, led_number, user_data) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._set_motors, int(large_motor), int(small_motor))

    def _set_motors(self, large: int, small: int) -> None:
        if (large, small) == self._motors:
            return
        self._motors = (large, small)
        self._send()

    def _send(self) -> None:
        large, small = self._motors
        self._sent_at = time.monotonic()
        # großer Motor = stark (tiefe Frequenz), kleiner Motor = schwach (hohe Frequenz)
        if large or small:
            self.on_rumble(self.index, small, large, self.RUMBLE_MS)
        else:
            self.on_rumble(self.index, 0, 0, 0)

    def tick(self) -> None:
        if any(self._motors) and time.monotonic() - self._sent_at >= self.RUMBLE_REFRESH:
            self._send()

    def close(self) -> None:
        self.detach()


def make_pad(index: int, on_rumble, dry_run: bool = False):
    return WinPad(index, on_rumble, dry_run) if WINDOWS else VirtualPad(index, on_rumble, dry_run)


def driver_status(dry_run: bool, pads: list | None = None) -> dict:
    """Für die Diagnose: virtuelle Pads möglich?"""
    if dry_run:
        return {"ok": False, "name": "keiner", "detail": "Testbetrieb ohne virtuelle Pads"}
    if WINDOWS:
        if vg is None:
            hint = "ViGEmBus-Treiber fehlt – RetroHub-Installer erneut ausführen"
            return {"ok": False, "name": "ViGEmBus", "detail": f"{hint} ({VIGEM_ERROR})" if VIGEM_ERROR else hint}
        failed = next((p.error for p in pads or [] if getattr(p, "error", None)), None)
        if failed:
            # Typisch direkt nach der Treiber-Installation: erst nach einem Neustart von Windows nutzbar
            return {"ok": False, "name": "ViGEmBus",
                    "detail": f"Treiber da, aber kein virtuelles Pad möglich ({failed}) – Windows neu starten"}
        active = sum(1 for p in pads or [] if p.ui is not None)
        return {"ok": True, "name": "ViGEmBus", "detail": f"bereit, {active} Pad(s) angeschlossen"}
    return {"ok": UInput is not None, "name": "uinput", "detail": "bereit" if UInput is not None else "python3-evdev fehlt"}


def _stick(v: int) -> int:
    return max(-32768, min(32767, int(v) * 64))


# ------------------------------------------------------------------ Profile (pro Controller)
# Tasten, die umbelegt werden können (PS/Home bleibt fest – öffnet das RetroHub-Menü)
REMAP_BITS = {"a": ("buttons", B_A), "b": ("buttons", B_B), "x": ("buttons", B_X), "y": ("buttons", B_Y),
              "l1": ("buttons", B_L1), "r1": ("buttons", B_R1), "l2": ("buttons", B_L2), "r2": ("buttons", B_R2),
              "l3": ("buttons", B_L3), "r3": ("buttons", B_R3), "select": ("misc", M_SELECT),
              "start": ("misc", M_START)}
REMAP_BUTTON_MASK = B_A | B_B | B_X | B_Y | B_L1 | B_R1 | B_L2 | B_R2 | B_L3 | B_R3
REMAP_MISC_MASK = M_SELECT | M_START
DEFAULT_PROFILE = {"remap": {}, "deadzone": 0.12, "sensitivity": 1.0, "trigger": 0.0, "rumble": 100}


def apply_profile(st: dict, prof: dict) -> dict:
    """Totzone, Empfindlichkeit, Trigger-Schwelle und Tastenbelegung auf Bluepad32-Rohwerte anwenden."""
    dz = max(0.0, min(0.6, float(prof.get("deadzone", 0.12))))
    gain = max(0.3, min(3.0, float(prof.get("sensitivity", 1.0))))
    for a, b in (("lx", "ly"), ("rx", "ry")):
        x, y = st[a] / 512.0, st[b] / 512.0
        m = (x * x + y * y) ** 0.5
        if m <= dz or m == 0:
            st[a] = st[b] = 0
            continue
        # Totzone ohne Sprung: der Rest des Wegs wird auf den vollen Bereich gestreckt
        scale = min(1.0, (m - dz) / (1.0 - dz) * gain) / m
        st[a] = max(-512, min(511, int(round(x * scale * 512))))
        st[b] = max(-512, min(511, int(round(y * scale * 512))))
    thr = max(0.0, min(0.9, float(prof.get("trigger", 0.0))))
    if thr > 0:
        limit = thr * 1023
        for axis, bit in (("brake", B_L2), ("throttle", B_R2)):
            v = st[axis]
            if v:
                if v < limit:
                    st[axis] = 0
                    st["buttons"] &= ~bit
                else:
                    st[axis] = int((v - limit) * 1023 / (1023 - limit))
                    st["buttons"] |= bit
    remap = prof.get("remap") or {}
    if remap:
        buttons = st["buttons"] & ~REMAP_BUTTON_MASK
        misc = st["misc"] & ~REMAP_MISC_MASK
        brake = throttle = 0
        for src, (field_, bit) in REMAP_BITS.items():
            dst = remap.get(src, src)
            if dst not in REMAP_BITS:
                dst = src
            if st[field_] & bit:
                dfield, dbit = REMAP_BITS[dst]
                if dfield == "buttons":
                    buttons |= dbit
                else:
                    misc |= dbit
        # analoge Trigger wandern mit ihrer Taste
        for src, axis in (("l2", "brake"), ("r2", "throttle")):
            dst = remap.get(src, src)
            if dst == "l2":
                brake = max(brake, st[axis])
            elif dst == "r2":
                throttle = max(throttle, st[axis])
        st.update(buttons=buttons, misc=misc, brake=brake, throttle=throttle)
    return st


def scale_rumble(prof: dict, weak: int, strong: int) -> tuple[int, int]:
    f = max(0, min(100, int(prof.get("rumble", 100)))) / 100
    return int(weak * f), int(strong * f)


# ------------------------------------------------------------------ Geräte-Modell
@dataclass
class Controller:
    esp: "Esp32"
    idx: int
    connected: bool = False
    model: str = ""
    ctype: int = 0
    bt_addr: str = ""
    battery: int = 0
    power: int = 0  # 0 unbekannt, 1 Akku, 2 lädt, 3 voll am Kabel
    pad: int | None = None
    last_state: dict = field(default_factory=dict)
    last_seq: int = -1
    # Navigation
    held: dict = field(default_factory=dict)
    # PS-Taste kurz gedrückt -> RetroHub-Menü im Spiel
    home_down: float | None = None
    home_clean: bool = False
    # nach dem Menü erst wieder ans Spiel, wenn alle Tasten losgelassen sind
    suppress: bool = False

    @property
    def key(self) -> str:
        return f"{self.esp.id}#{self.idx}"


@dataclass
class Esp32:
    id: str
    addr: tuple
    name: str = "ESP32"
    fw: str = "?"
    link: str = "?"
    rssi: int = 0
    flags: int = 0
    max_ctrl: int = 4
    uptime: int = 0
    free_heap: int = 0
    last_seen: float = 0.0
    online: bool = True
    controllers: dict[int, Controller] = field(default_factory=dict)
    # Funk-Laufzeit (Server -> ESP32 -> Server), letzte 30 Messungen
    rtts: deque = field(default_factory=lambda: deque(maxlen=30))
    pings: deque = field(default_factory=lambda: deque(maxlen=30))
    # Firmware-Update übers Netzwerk: {"state", "percent", "error", "from", "since"}
    ota: dict | None = None
    # gekoppelte Controller laut ESP32 (ab Firmware 1.4, sonst None) und offenes Kopplungsfenster
    known: list | None = None
    pairing_left: int = 0

    def ctrl(self, idx: int) -> Controller:
        if idx not in self.controllers:
            self.controllers[idx] = Controller(self, idx)
        return self.controllers[idx]


def mac_str(raw: bytes) -> str:
    return ":".join(f"{b:02x}" for b in raw)


def cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


# ------------------------------------------------------------------ Daemon
NAV_DIRS = (("up", DPAD_UP), ("down", DPAD_DOWN), ("left", DPAD_LEFT), ("right", DPAD_RIGHT))
NAV_BUTTONS = (("a", "buttons", B_A), ("b", "buttons", B_B), ("x", "buttons", B_X), ("y", "buttons", B_Y),
               ("l1", "buttons", B_L1), ("r1", "buttons", B_R1), ("start", "misc", M_START),
               ("select", "misc", M_SELECT), ("home", "misc", M_SYSTEM))
NAV_DELAY, NAV_REPEAT = 0.40, 0.11
HOME_TAP_MAX = 0.6  # Sekunden: kürzer gedrückt (ohne andere Taste) = RetroHub-Menü


class Daemon(asyncio.DatagramProtocol):
    def __init__(self, port: int, n_pads: int, sock_path: Path, sock_group: str, dry_run: bool,
                 tcp_port: int = 48201):
        self.port = port
        self.sock_path = sock_path
        self.sock_group = sock_group
        self.tcp_port = tcp_port
        self.dry_run = dry_run
        self.transport: asyncio.DatagramTransport | None = None
        self.esps: dict[str, Esp32] = {}
        self.pads = [make_pad(i + 1, self.send_rumble, dry_run) for i in range(n_pads)]
        self.clients: set[asyncio.StreamWriter] = set()
        self.cfg = {"allow_new": False, "nav": True, "deadzone": 0.12, "fixed_slots": {}, "profiles": {},
                    "capture": False}
        # entkoppelte Controller: meldet ein (offline gewesener) ESP32 sie noch, wird erneut entkoppelt
        self.forgotten: set[str] = set()
        self._status_dirty = True

    # ---------- UDP ----------
    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        if len(data) < 4 or data[:2] != MAGIC or data[2] != VERSION:
            return
        kind = data[3]
        try:
            if kind == T_STATE and len(data) >= STATE.size:
                self._on_state(data, addr)
            elif kind == T_HELLO and len(data) >= HELLO.size:
                self._on_hello(data, addr)
            elif kind == T_INFO and len(data) >= INFO.size:
                self._on_info(data, addr)
            elif kind == T_HEARTBEAT and len(data) >= HEARTBEAT.size:
                self._on_heartbeat(data, addr)
            elif kind == T_PONG and len(data) >= PING.size:
                self._on_pong(data, addr)
            elif kind == T_OTA_STATUS and len(data) >= OTA_STATUS.size:
                self._on_ota_status(data, addr)
            elif kind == T_KNOWN and len(data) >= KNOWN.size:
                self._on_known(data, addr)
        except struct.error as exc:
            log.debug("Defektes Paket von %s: %s", addr, exc)

    def _esp_for(self, addr, esp_id: str | None = None) -> Esp32 | None:
        if esp_id:
            esp = self.esps.get(esp_id)
            if not esp:
                esp = self.esps[esp_id] = Esp32(esp_id, addr)
                log.info("Neuer ESP32 %s von %s", esp_id, addr[0])
                self._status_dirty = True
            if esp.addr != addr or not esp.online:
                esp.addr, esp.online = addr, True
                self._status_dirty = True
            esp.last_seen = time.monotonic()
            return esp
        for esp in self.esps.values():
            if esp.addr == addr:
                esp.last_seen = time.monotonic()
                return esp
        return None

    def _ack(self, addr) -> None:
        self.transport.sendto(ACK.pack(MAGIC, VERSION, T_ACK, self.port, 0, 0), addr)

    def _on_hello(self, data: bytes, addr) -> None:
        _, _, _, mac, fa, fb, fc, link, max_ctrl, flags, name = HELLO.unpack_from(data)
        esp = self._esp_for(addr, mac_str(mac))
        fw = f"{fa}.{fb}.{fc}"
        if esp.ota and esp.ota.get("state") in ("running", "done") and fw != esp.ota.get("from"):
            log.info("ESP32 %s läuft jetzt mit Firmware %s", esp.id, fw)
            esp.ota = {"state": "updated", "percent": 100, "error": None, "from": esp.ota.get("from"), "to": fw,
                       "since": time.monotonic()}
        elif esp.ota and esp.ota.get("state") == "done" and fw == esp.ota.get("from"):
            esp.ota = {**esp.ota, "state": "failed", "error": "Neue Firmware ist nicht gestartet – alte läuft weiter",
                       "since": time.monotonic()}
        esp.fw, esp.link, esp.max_ctrl, esp.flags = fw, "Ethernet" if link == 0 else "WLAN", max_ctrl, flags
        esp.name = cstr(name) or "ESP32"
        for c in esp.controllers.values():
            c.last_seq = -1  # ESP32 hat (neu) angemeldet – Zähler beginnt von vorn
        self._ack(addr)
        self._send_cmd(esp, CMD_ALLOW_NEW, 1 if self.cfg["allow_new"] else 0)
        for c in esp.controllers.values():
            if c.connected and c.pad:
                self._send_player(c)
        self._status_dirty = True

    def _on_heartbeat(self, data: bytes, addr) -> None:
        _, _, _, mac, uptime, rssi, link, flags, n_conn, heap = HEARTBEAT.unpack_from(data)
        esp = self._esp_for(addr, mac_str(mac))
        if (esp.flags, esp.rssi // 5) != (flags, rssi // 5):
            self._status_dirty = True
        esp.uptime, esp.rssi, esp.flags, esp.free_heap = uptime, rssi, flags, heap
        esp.link = "Ethernet" if link == 0 else "WLAN"
        self._ack(addr)

    def _on_info(self, data: bytes, addr) -> None:
        esp = self._esp_for(addr)
        if not esp:
            return
        _, _, _, idx, connected, battery, power, ctype, bt, model = INFO.unpack_from(data)
        c = esp.ctrl(idx)
        was = c.connected
        c.connected, c.battery, c.power, c.ctype = bool(connected), battery, power, ctype
        c.bt_addr, c.model = mac_str(bt), cstr(model) or CONTROLLER_TYPES.get(ctype, f"Typ {ctype}")
        if c.connected and not was:
            self.forgotten.discard(c.bt_addr)  # neu gekoppelt
            self._assign(c)
            log.info("Controller verbunden: %s (%s) -> Spieler %s", c.model, c.bt_addr, c.pad)
        elif not c.connected and was:
            log.info("Controller getrennt: %s (Spieler %s)", c.model, c.pad)
            self._release(c)
        self._status_dirty = True

    def _on_state(self, data: bytes, addr) -> None:
        esp = self._esp_for(addr)
        if not esp:
            return
        _, _, _, seq, idx, flags, dpad, misc, buttons, lx, ly, rx, ry, brake, throttle = STATE.unpack_from(data)
        c = esp.ctrl(idx)
        if not flags & 1:
            if c.connected:
                c.connected = False
                self._release(c)
                self._status_dirty = True
            return
        # Duplikate und leicht verspätete Pakete verwerfen (seq läuft über 16 Bit um).
        # Ein großer Sprung zurück heißt: ESP32 neu gestartet -> akzeptieren.
        if c.last_seq >= 0:
            back = (c.last_seq - seq) & 0xFFFF
            if back < 64:
                return
        c.last_seq = seq
        if not c.connected:
            c.connected = True
            self._assign(c)
            self._status_dirty = True
        st = dict(dpad=dpad, buttons=buttons, misc=misc, lx=lx, ly=ly, rx=rx, ry=ry, brake=brake, throttle=throttle)
        st = apply_profile(st, self.profile(c.bt_addr))
        nav = self.nav_active
        self._home_tap(c, st, nav)
        if c.pad:
            if self.cfg["capture"]:
                pass  # RetroHub-Menü offen: Eingaben gehen nur ans Menü
            elif c.suppress:
                if not (st["buttons"] or st["misc"] or st["dpad"]):
                    c.suppress = False
                    self.pads[c.pad - 1].emit(st)
            else:
                self.pads[c.pad - 1].emit(st)
        if nav:
            self._nav_update(c, st)
        c.last_state = st

    def _on_known(self, data: bytes, addr) -> None:
        esp = self._esp_for(addr)
        if not esp:
            return
        _, _, _, count, _r, left, raw = KNOWN.unpack_from(data)
        known = [mac_str(raw[i * 6:i * 6 + 6]) for i in range(min(count, 16))]
        for a in known:
            if a in self.forgotten:
                self._send_forget(esp, a)
        if known != esp.known or (left > 0) != (esp.pairing_left > 0):
            self._status_dirty = True
        esp.known, esp.pairing_left = known, left

    def _on_pong(self, data: bytes, addr) -> None:
        esp = self._esp_for(addr)
        if not esp:
            return
        _, _, _, token = PING.unpack_from(data)
        rtt = (int(time.monotonic() * 1000) - token) & 0xFFFFFFFF
        if rtt < 5000 and token in esp.pings:
            esp.rtts.append(rtt)

    def _on_ota_status(self, data: bytes, addr) -> None:
        esp = self._esp_for(addr)
        if not esp:
            return
        _, _, _, state, percent, http, err = OTA_STATUS.unpack_from(data)
        st = OTA_STATES.get(state, "idle")
        error = None
        if st == "failed":
            error = {-1: "Server nicht erreichbar", -3: "Download abgebrochen"}.get(err)
            if err == -2:
                error = f"Firmware-Datei nicht abrufbar (HTTP {http})" if http else "Ungültige Antwort vom Server"
            elif error is None:
                error = f"Fehler 0x{err & 0xFFFFFFFF:x}"
        prev = esp.ota or {}
        esp.ota = {"state": st, "percent": percent, "error": error, "from": prev.get("from", esp.fw),
                   "since": prev.get("since", time.monotonic())}
        log.info("Firmware-Update %s: %s %s%%%s", esp.id, st, percent, f" ({error})" if error else "")
        self._status_dirty = True

    def start_ota(self, esp: Esp32, port: int) -> None:
        if not self.transport:
            return
        esp.ota = {"state": "requested", "percent": 0, "error": None, "from": esp.fw, "since": time.monotonic()}
        self.transport.sendto(OTA.pack(MAGIC, VERSION, T_OTA, port, 0), esp.addr)
        self._status_dirty = True

    def _ping(self, esp: Esp32) -> None:
        if not self.transport:
            return
        token = int(time.monotonic() * 1000) & 0xFFFFFFFF
        esp.pings.append(token)
        self.transport.sendto(PING.pack(MAGIC, VERSION, T_PING, token), esp.addr)

    @staticmethod
    def _rtt_stats(esp: Esp32) -> dict:
        if not esp.rtts:
            return {"rtt_ms": None}
        vals = sorted(esp.rtts)
        answered = len(esp.rtts)
        sent = max(len(esp.pings) - 1, 1)  # der jüngste PING kann noch unterwegs sein
        return {"rtt_ms": esp.rtts[-1], "rtt_median": vals[len(vals) // 2], "rtt_max": vals[-1],
                "rtt_loss": round(max(0, sent - answered) * 100 / sent)}

    def profile(self, bt_addr: str) -> dict:
        prof = (self.cfg.get("profiles") or {}).get(bt_addr)
        if prof:
            return prof
        return {**DEFAULT_PROFILE, "deadzone": float(self.cfg.get("deadzone", 0.12))}

    @property
    def nav_active(self) -> bool:
        return bool(self.cfg["nav"] or self.cfg["capture"])

    def _home_tap(self, c: Controller, st: dict, nav: bool) -> None:
        """PS-Taste kurz und allein gedrückt (im Spiel) -> Server öffnet das RetroHub-Menü."""
        home = bool(st["misc"] & M_SYSTEM)
        was = bool((c.last_state or {}).get("misc", 0) & M_SYSTEM)
        if home and not was:
            c.home_down = None if nav else time.monotonic()
            c.home_clean = True
        elif home:
            if st["buttons"] or st["dpad"] or st["misc"] & ~M_SYSTEM:
                c.home_clean = False  # Kombination (z. B. PS + X) gehört RetroArch
        elif was and c.home_down is not None:
            if c.home_clean and time.monotonic() - c.home_down <= HOME_TAP_MAX and not self.nav_active:
                self._broadcast({"type": "home_tap", "pad": c.pad, "bt_addr": c.bt_addr})
            c.home_down = None

    # ---------- Slots ----------
    def _assign(self, c: Controller) -> None:
        if c.pad:
            return
        used = {x.pad for esp in self.esps.values() for x in esp.controllers.values() if x.pad}
        wanted = self.cfg.get("fixed_slots", {}).get(c.bt_addr)
        free = [i for i in range(1, len(self.pads) + 1) if i not in used]
        if wanted and int(wanted) in free:
            c.pad = int(wanted)
        elif free:
            # feste Slots anderer Controller möglichst freihalten
            reserved = {int(v) for k, v in self.cfg.get("fixed_slots", {}).items() if k != c.bt_addr}
            pref = [i for i in free if i not in reserved] or free
            c.pad = pref[0]
        else:
            c.pad = None
            log.warning("Kein freier Spieler-Slot für %s", c.bt_addr)
            return
        self.pads[c.pad - 1].attach()
        self._send_player(c)

    def _release(self, c: Controller) -> None:
        if c.pad:
            self.pads[c.pad - 1].neutral()
            self.pads[c.pad - 1].detach()
        c.pad = None
        c.held.clear()
        c.last_seq = -1

    # ---------- Senden ----------
    def _send_cmd(self, esp: Esp32, cmd: int, arg: int = 0) -> None:
        if self.transport and esp.online:
            self.transport.sendto(CMD.pack(MAGIC, VERSION, T_CMD, cmd, arg), esp.addr)

    def _send_forget(self, esp: Esp32, bt_addr: str) -> None:
        if self.transport and esp.online:
            raw = bytes(int(x, 16) for x in bt_addr.split(":"))
            self.transport.sendto(FORGET_ONE.pack(MAGIC, VERSION, T_FORGET_ONE, raw, 0), esp.addr)

    def forget_controller(self, bt_addr: str) -> None:
        """Einen Controller auf allen Empfängern entkoppeln (Firmware ab 1.4), ältere trennen ihn nur."""
        bt_addr = bt_addr.lower()
        self.forgotten.add(bt_addr)
        for esp in self.esps.values():
            self._send_forget(esp, bt_addr)
            for c in esp.controllers.values():
                if c.connected and c.bt_addr == bt_addr:
                    self._send_cmd(esp, CMD_DISCONNECT, c.idx)
            if esp.known and bt_addr in esp.known:
                esp.known = [a for a in esp.known if a != bt_addr]
        self._status_dirty = True

    def _send_player(self, c: Controller) -> None:
        if not self.transport or not c.esp.online:
            return
        r, g, b = PLAYER_COLORS.get(c.pad or 0, (0, 0, 0))
        self.transport.sendto(PLAYER.pack(MAGIC, VERSION, T_PLAYER, c.idx, c.pad or 0, r, g, b), c.esp.addr)

    def send_rumble(self, pad: int, weak: int, strong: int, ms: int, force: bool = False) -> None:
        for esp in self.esps.values():
            for c in esp.controllers.values():
                if c.pad == pad and c.connected and esp.online and self.transport:
                    w, s = (weak, strong) if force else scale_rumble(self.profile(c.bt_addr), weak, strong)
                    if (w or s) or not (weak or strong):
                        self.transport.sendto(RUMBLE.pack(MAGIC, VERSION, T_RUMBLE, c.idx, w, s, 0, ms), esp.addr)

    # ---------- Navigation für die Couch-Oberfläche ----------
    def _nav_emit(self, action: str, c: Controller) -> None:
        msg = {"type": "nav", "action": action, "pad": c.pad}
        if self.cfg["capture"]:
            msg["capture"] = True  # nur fürs RetroHub-Menü im Spiel
        self._broadcast(msg)

    def _nav_update(self, c: Controller, st: dict) -> None:
        now = time.monotonic()
        d = st["dpad"]
        # linker Stick als Steuerkreuz
        if st["ly"] < -256:
            d |= DPAD_UP
        if st["ly"] > 256:
            d |= DPAD_DOWN
        if st["lx"] < -256:
            d |= DPAD_LEFT
        if st["lx"] > 256:
            d |= DPAD_RIGHT
        for name, bit in NAV_DIRS:
            if d & bit:
                if name not in c.held:
                    c.held[name] = now + NAV_DELAY
                    self._nav_emit(name, c)
            else:
                c.held.pop(name, None)
        prev = c.last_state or {}
        for name, field_, bit in NAV_BUTTONS:
            if st[field_] & bit and not prev.get(field_, 0) & bit:
                self._nav_emit(name, c)

    async def nav_repeat_loop(self) -> None:
        while True:
            await asyncio.sleep(0.03)
            if not self.nav_active:
                continue
            now = time.monotonic()
            for esp in self.esps.values():
                for c in esp.controllers.values():
                    for name, due in list(c.held.items()):
                        if now >= due:
                            c.held[name] = now + NAV_REPEAT
                            self._nav_emit(name, c)

    # ---------- Wartung ----------
    async def housekeeping_loop(self) -> None:
        tick = 0
        while True:
            await asyncio.sleep(1)
            tick += 1
            now = time.monotonic()
            for esp in self.esps.values():
                if esp.ota and esp.ota["state"] in ("requested", "running", "done") \
                        and now - esp.ota["since"] > (30 if esp.ota["state"] == "requested" else 240):
                    msg = "ESP32 hat nicht reagiert – Firmware 1.3 oder neuer nötig" \
                        if esp.ota["state"] == "requested" else "Keine Rückmeldung nach dem Update"
                    esp.ota = {**esp.ota, "state": "failed", "error": msg, "since": now}
                    self._status_dirty = True
                elif esp.ota and esp.ota["state"] in ("updated", "failed") and now - esp.ota["since"] > 900:
                    esp.ota = None  # Ergebnis nach 15 Minuten ausblenden
                    self._status_dirty = True
                if esp.online:
                    self._ping(esp)
                    if tick % 5 == 0 and esp.rtts:
                        self._status_dirty = True  # Messwerte alle 5 s an die Oberfläche
                if esp.online and now - esp.last_seen > 5:
                    log.warning("ESP32 %s antwortet nicht mehr", esp.id)
                    esp.online = False
                    for c in esp.controllers.values():
                        if c.connected:
                            c.connected = False
                            self._release(c)
                    self._status_dirty = True
            for pad in self.pads:
                pad.tick()
            if self._status_dirty:
                self._status_dirty = False
                self._broadcast(self.status())

    def status(self) -> dict:
        esps = []
        for esp in self.esps.values():
            esps.append({
                "id": esp.id, "name": esp.name, "ip": esp.addr[0], "fw": esp.fw, "link": esp.link, "rssi": esp.rssi,
                "online": esp.online, "uptime": esp.uptime, "free_heap": esp.free_heap, **self._rtt_stats(esp),
                "ota": {k: v for k, v in esp.ota.items() if k != "since"} if esp.ota else None,
                "allow_new": not bool(esp.flags & FLAG_LOCKED), "pairing_left": esp.pairing_left,
                "known": esp.known,
                "controllers": [{"index": c.idx, "connected": c.connected, "model": c.model, "bt_addr": c.bt_addr,
                                 "battery": c.battery, "power": c.power, "pad": c.pad, "ctype": c.ctype}
                                for c in esp.controllers.values() if c.connected],
            })
        pads = [{"pad": p.index, "active": p.ui is not None,
                 "owner": next((f"{c.model} ({c.bt_addr})" for esp in self.esps.values()
                                for c in esp.controllers.values() if c.pad == p.index), None)}
                for p in self.pads]
        return {"type": "status", "esp32": esps, "pads": pads, "capture": self.cfg["capture"],
                "driver": driver_status(self.dry_run, self.pads)}

    # ---------- Steuer-Socket ----------
    def _broadcast(self, msg: dict) -> None:
        line = (json.dumps(msg) + "\n").encode()
        for w in list(self.clients):
            try:
                w.write(line)
            except (ConnectionError, RuntimeError):
                self.clients.discard(w)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.clients.add(writer)
        writer.write((json.dumps(self.status()) + "\n").encode())
        try:
            while line := await reader.readline():
                try:
                    self._command(json.loads(line))
                except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                    log.warning("Ungültiger Befehl: %s", exc)
        except ConnectionError:
            pass
        finally:
            self.clients.discard(writer)
            writer.close()

    def _command(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "config":
            old_allow, old_capture = self.cfg["allow_new"], self.cfg["capture"]
            for k in ("allow_new", "nav", "deadzone", "fixed_slots", "profiles", "capture"):
                if k in msg:
                    self.cfg[k] = msg[k]
            if self.cfg["capture"] != old_capture:
                for esp in self.esps.values():
                    for c in esp.controllers.values():
                        if self.cfg["capture"]:
                            if c.pad:
                                self.pads[c.pad - 1].neutral()
                        else:
                            c.suppress = True
                self._status_dirty = True
            if not self.nav_active:
                for esp in self.esps.values():
                    for c in esp.controllers.values():
                        c.held.clear()
            if old_allow != self.cfg["allow_new"]:
                for esp in self.esps.values():
                    self._send_cmd(esp, CMD_ALLOW_NEW, 1 if self.cfg["allow_new"] else 0)
        elif cmd == "forget_controller":
            self.forget_controller(str(msg["bt_addr"]))
        elif cmd == "esp32":
            esp = self.esps.get(msg["id"])
            if not esp:
                return
            action = msg["action"]
            if action in ("allow_new", "deny_new"):
                self._send_cmd(esp, CMD_ALLOW_NEW, 1 if action == "allow_new" else 0)
            elif action == "forget":
                self._send_cmd(esp, CMD_FORGET)
            elif action == "reboot":
                self._send_cmd(esp, CMD_REBOOT)
            elif action == "ota":
                self.start_ota(esp, int(msg.get("port") or 8787))
            elif action == "disconnect" and msg.get("index") is not None:
                self._send_cmd(esp, CMD_DISCONNECT, int(msg["index"]))
        elif cmd == "rumble_test":
            if msg.get("bt_addr"):
                # mit der Stärke aus dem (ggf. noch ungespeicherten) Profil testen
                prof = {**self.profile(msg["bt_addr"]), **({"rumble": msg["rumble"]} if "rumble" in msg else {})}
                w, s = scale_rumble(prof, 160, 255)
                for esp in self.esps.values():
                    for c in esp.controllers.values():
                        if c.connected and c.bt_addr == msg["bt_addr"] and esp.online and self.transport and (w or s):
                            self.transport.sendto(RUMBLE.pack(MAGIC, VERSION, T_RUMBLE, c.idx, w, s, 0, 400), esp.addr)
            else:
                self.send_rumble(int(msg["pad"]), 160, 255, 400, force=True)

    # ---------- Start ----------
    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", self.port),
                                            family=socket.AF_INET, allow_broadcast=True)
        for pad in self.pads:
            if pad.fd is not None:
                loop.add_reader(pad.fd, pad.handle_ff)
            pad.neutral()
        if WINDOWS:
            # Nur lokal erreichbar – RetroHub läuft auf demselben PC
            server = await asyncio.start_server(self._client, "127.0.0.1", self.tcp_port)
            where = f"TCP 127.0.0.1:{self.tcp_port}"
        else:
            self.sock_path.parent.mkdir(parents=True, exist_ok=True)
            if self.sock_path.exists():
                self.sock_path.unlink()
            server = await asyncio.start_unix_server(self._client, path=str(self.sock_path))
            try:
                gid = grp.getgrnam(self.sock_group).gr_gid
                os.chown(self.sock_path, -1, gid)
                os.chmod(self.sock_path, 0o660)
            except (KeyError, PermissionError):
                os.chmod(self.sock_path, 0o666)
            where = str(self.sock_path)
        log.info("Lausche auf UDP %d, %d virtuelle Gamepads, Steuerung %s", self.port, len(self.pads), where)
        async with server:
            await asyncio.gather(self.nav_repeat_loop(), self.housekeeping_loop())


def main() -> None:
    ap = argparse.ArgumentParser(description="RetroHub Input-Daemon")
    ap.add_argument("--port", type=int, default=int(os.environ.get("RETROHUB_UDP_PORT", 48200)))
    ap.add_argument("--pads", type=int, default=int(os.environ.get("RETROHUB_PADS", 4)))
    ap.add_argument("--socket", default=os.environ.get("RETROHUB_INPUTD_SOCKET", "/run/retrohub/inputd.sock"))
    ap.add_argument("--group", default="retrohub")
    ap.add_argument("--tcp-port", type=int, default=int(os.environ.get("RETROHUB_INPUTD_PORT", 48201)),
                    help="Windows: Steuerung über TCP auf 127.0.0.1")
    ap.add_argument("--log-file", default=os.environ.get("RETROHUB_INPUTD_LOG", ""))
    ap.add_argument("--dry-run", action="store_true", help="ohne virtuelle Pads (zum Testen)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        **({"filename": args.log_file, "encoding": "utf-8"} if args.log_file else {}))
    if WINDOWS:
        if vg is None and not args.dry_run:
            # trotzdem starten: ESP32-Status und Navigation im Menü gehen auch ohne Treiber
            log.error("Keine virtuellen Gamepads: %s", driver_status(False)["detail"])
        pads = max(0, min(4, args.pads))  # XInput kennt höchstens vier
    else:
        if UInput is None and not args.dry_run:
            raise SystemExit("python3-evdev fehlt (apt install python3-evdev)")
        pads = max(0, min(8, args.pads))
    daemon = Daemon(args.port, pads, Path(args.socket), args.group, args.dry_run, args.tcp_port)
    asyncio.run(daemon.run())


if __name__ == "__main__":
    main()
