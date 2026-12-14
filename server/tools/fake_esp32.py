#!/usr/bin/env python3
"""Simuliert einen ESP32-Empfänger mit Controllern – zum Testen ohne Hardware.

  python3 fake_esp32.py --server 192.168.1.50            # verbindet sich, drückt ein paar Tasten
  python3 fake_esp32.py --server 192.168.1.50 --hold     # bleibt verbunden (Strg+C beendet)

Mit --hold spielt er auch ein Firmware-Update durch: Datei per HTTP vom Server holen,
Fortschritt melden, "neu starten" und sich mit der Version aus der Datei neu anmelden.

Ab --fw 1.4 meldet er die gekoppelten Controller, versteht "einen Controller entkoppeln" und
koppelt mit --pair-new einen zweiten Controller, sobald das Kopplungsfenster offen ist.

--control PORT öffnet einen UDP-Port für Testbefehle (eine Zeile je Paket):
  tap home | tap a | hold home 1.0 | battery 40 | power 2 | combo home x
  (power: 0 unbekannt, 1 Akku, 2 lädt, 3 voll am Kabel)
"""
import argparse
import socket
import struct
import time
import urllib.request

MAGIC, VER = b"RH", 1
HELLO = struct.Struct("<2sBB6s3BBBB24s")
STATE = struct.Struct("<2sBBHBBBBHhhhhHH")
INFO = struct.Struct("<2sBBBBBBH6s32s")
HEARTBEAT = struct.Struct("<2sBB6sIbBBBI")
OTA_STATUS = struct.Struct("<2sBBBBHi")
KNOWN = struct.Struct("<2sBBBBH96s")
NAMES = {0x81: "ACK", 0x82: "RUMBLE", 0x83: "PLAYER", 0x84: "CMD", 0x85: "PING", 0x86: "OTA", 0x87: "FORGET_ONE"}
BTN = {"a": 1, "b": 2, "x": 4, "y": 8, "l1": 16, "r1": 32, "l2": 64, "r2": 128}
MISC = {"home": 1, "select": 2, "start": 4}
DPAD = {"up": 1, "down": 2, "right": 4, "left": 8}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=48200)
    ap.add_argument("--hold", action="store_true")
    ap.add_argument("--fw", default="1.4.0", help="gemeldete Firmware-Version")
    ap.add_argument("--pair-new", action="store_true", help="zweiten Controller koppeln, wenn das Fenster offen ist")
    ap.add_argument("--battery", type=int, default=200, help="Akku roh 1..255 (0 = unbekannt)")
    ap.add_argument("--power", type=int, default=1, help="0 unbekannt, 1 Akku, 2 lädt, 3 voll")
    ap.add_argument("--control", type=int, default=0, help="UDP-Port für Testbefehle")
    a = ap.parse_args()
    mac = bytes.fromhex("24dcc3a1b2c3")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.05)
    ctl = None
    if a.control:
        ctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ctl.bind(("127.0.0.1", a.control))
        ctl.setblocking(False)
    dst = (a.server, a.port)
    fw = [int(x) for x in a.fw.split(".")]
    modern = tuple(fw) >= (1, 4, 0)
    # Controller: Index -> (Adresse, Modell, Typ, Akku roh, Strom)
    ctrls = {0: [bytes.fromhex("a0ab51112233"), b"DualSense", 16, a.battery, a.power]}
    known = [bytes.fromhex("a0ab51112233"), bytes.fromhex("c4cbd1445566")]  # zweiter: gekoppelt, aber aus
    seqs = {}
    pairing_until = [0.0]

    def hello():
        flags = 1 if time.time() < pairing_until[0] else 2
        s.sendto(HELLO.pack(MAGIC, VER, 0x01, mac, *fw, 0, 4, flags, b"Wohnzimmer"), dst)

    def info(idx, connected=True):
        addr, model, ctype, bat, power = ctrls[idx]
        s.sendto(INFO.pack(MAGIC, VER, 0x03, idx, 1 if connected else 0, bat, power, ctype, addr, model), dst)

    def send_known():
        if not modern:
            return
        left = max(0, int(pairing_until[0] - time.time()))
        raw = b"".join(known[:16]).ljust(96, b"\0")
        s.sendto(KNOWN.pack(MAGIC, VER, 0x07, len(known[:16]), 0, left, raw), dst)

    def state(idx=0, buttons=0, dpad=0, misc=0, lx=0, ly=0, connected=True):
        seqs[idx] = (seqs.get(idx, 0) + 1) & 0xFFFF
        s.sendto(STATE.pack(MAGIC, VER, 0x02, seqs[idx], idx, 1 if connected else 0, dpad, misc, buttons,
                            lx, ly, 0, 0, 0, 0), dst)

    def ota(port, src):
        """Wie rh_ota.c: App-Abbild laden, Fortschritt melden, neu starten."""
        url = f"http://{src[0]}:{port}/download/retrohub-esp32-wifi-app.bin"
        print("  OTA von", url)
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                total, got, blob = int(r.headers.get("Content-Length") or 0), 0, b""
                while chunk := r.read(65536):
                    blob += chunk
                    got += len(chunk)
                    s.sendto(OTA_STATUS.pack(MAGIC, VER, 0x06, 1, got * 100 // max(total, 1), 0, 0), src)
                    time.sleep(0.05)
        except urllib.error.HTTPError as e:
            s.sendto(OTA_STATUS.pack(MAGIC, VER, 0x06, 3, 0, e.code, -2), src)
            return
        except OSError:
            s.sendto(OTA_STATUS.pack(MAGIC, VER, 0x06, 3, 0, 0, -1), src)
            return
        s.sendto(OTA_STATUS.pack(MAGIC, VER, 0x06, 2, 100, 200, 0), src)
        new = blob[48:80].split(b"\0", 1)[0].decode()
        print("  OTA fertig,", len(blob), "Bytes, Version", new, "– Neustart")
        time.sleep(1.5)
        fw[:] = [int(x) for x in new.split(".")]
        hello()

    def recv_all():
        while True:
            try:
                data, src = s.recvfrom(128)
            except socket.timeout:
                return
            kind = data[3] if len(data) >= 4 else 0
            if len(data) >= 8 and kind == 0x85:  # PING -> sofort PONG (wie Firmware 1.2)
                s.sendto(data[:3] + bytes([0x05]) + data[4:8], src)
                continue
            if len(data) >= 8 and kind == 0x86:  # OTA (ab Firmware 1.3)
                ota(struct.unpack_from("<H", data, 4)[0], src)
                continue
            print("  <-", NAMES.get(kind, hex(kind)), data[4:].hex(), flush=True)
            if kind == 0x84 and len(data) >= 6:
                cmd, arg = data[4], data[5]
                if cmd == 1:
                    pairing_until[0] = time.time() + 300 if arg else 0
                    send_known()
                elif cmd == 4 and arg in ctrls:
                    info(arg, connected=False)
                    state(arg, connected=False)
                    del ctrls[arg]
            elif kind == 0x87 and modern and len(data) >= 12:
                addr = data[4:10]
                if addr in known:
                    known.remove(addr)
                for idx, c in list(ctrls.items()):
                    if c[0] == addr:
                        info(idx, connected=False)
                        state(idx, connected=False)
                        del ctrls[idx]
                send_known()

    def press(misc=0, buttons=0, dpad=0, secs=0.1):
        state(0, buttons, dpad, misc)
        end = time.time() + secs
        while time.time() < end:
            time.sleep(0.03)
            state(0, buttons, dpad, misc)
        state(0)

    def control():
        if not ctl:
            return
        while True:
            try:
                data, _ = ctl.recvfrom(256)
            except BlockingIOError:
                return
            parts = data.decode().split()
            if not parts or 0 not in ctrls:
                continue
            print("  Test:", " ".join(parts), flush=True)
            if parts[0] == "tap" or parts[0] == "hold":
                name = parts[1]
                secs = float(parts[2]) if len(parts) > 2 else 0.12
                press(MISC.get(name, 0), BTN.get(name, 0), DPAD.get(name, 0), secs)
            elif parts[0] == "combo":
                misc = sum(MISC.get(p, 0) for p in parts[1:])
                btn = sum(BTN.get(p, 0) for p in parts[1:])
                state(0, 0, 0, misc)
                time.sleep(0.05)
                press(misc, btn, 0, 0.15)
            elif parts[0] == "battery":
                ctrls[0][3] = int(parts[1])
                info(0)
            elif parts[0] == "power":
                ctrls[0][4] = int(parts[1])
                info(0)

    hello()
    recv_all()
    info(0)
    recv_all()
    for btn, dpad in ((0, 2), (0, 0), (0, 8), (0, 0), (1, 0), (0, 0)):
        state(0, btn, dpad)
        time.sleep(0.15)
        recv_all()
    t0 = time.time()
    last_hb = 0.0
    while a.hold or time.time() - t0 < 3:
        now = time.time()
        if now - last_hb >= 1:
            last_hb = now
            n = len(ctrls)
            s.sendto(HEARTBEAT.pack(MAGIC, VER, 0x04, mac, int(now - t0), -40, 0,
                                    1 if now < pairing_until[0] else 2, n, 120000), dst)
            for idx in ctrls:
                state(idx)
            send_known()
            if a.pair_new and now < pairing_until[0] and 1 not in ctrls:
                ctrls[1] = [bytes.fromhex("c8e2d1778899"), b"Xbox Wireless Controller", 37, 0, 0]
                if ctrls[1][0] not in known:
                    known.append(ctrls[1][0])
                print("  neuer Controller gekoppelt", flush=True)
                info(1)
                send_known()
        recv_all()
        control()
        time.sleep(0.02)
    for idx in list(ctrls):
        info(idx, connected=False)
    print("fertig")


if __name__ == "__main__":
    main()
