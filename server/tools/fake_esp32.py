#!/usr/bin/env python3
"""Simuliert einen ESP32-Empfänger mit einem Controller – zum Testen ohne Hardware.

  python3 fake_esp32.py --server 192.168.1.50            # verbindet sich, drückt ein paar Tasten
  python3 fake_esp32.py --server 192.168.1.50 --hold     # bleibt verbunden (Strg+C beendet)
"""
import argparse
import socket
import struct
import time

MAGIC, VER = b"RH", 1
HELLO = struct.Struct("<2sBB6s3BBBB24s")
STATE = struct.Struct("<2sBBHBBBBHhhhhHH")
INFO = struct.Struct("<2sBBBBBBH6s32s")
HEARTBEAT = struct.Struct("<2sBB6sIbBBBI")
NAMES = {0x81: "ACK", 0x82: "RUMBLE", 0x83: "PLAYER", 0x84: "CMD", 0x85: "PING"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=48200)
    ap.add_argument("--hold", action="store_true")
    a = ap.parse_args()
    mac = bytes.fromhex("24dcc3a1b2c3")
    bt = bytes.fromhex("a0ab51112233")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.2)
    dst = (a.server, a.port)
    seq = 0

    def recv_all():
        while True:
            try:
                data, src = s.recvfrom(64)
                if len(data) >= 8 and data[3] == 0x85:  # PING -> sofort PONG (wie Firmware 1.2)
                    s.sendto(data[:3] + bytes([0x05]) + data[4:8], src)
                    continue
            except socket.timeout:
                return
            print("  <-", NAMES.get(data[3], hex(data[3])), data[4:].hex())

    def state(buttons=0, dpad=0, misc=0, lx=0, ly=0):
        nonlocal seq
        seq = (seq + 1) & 0xFFFF
        s.sendto(STATE.pack(MAGIC, VER, 0x02, seq, 0, 1, dpad, misc, buttons, lx, ly, 0, 0, 0, 0), dst)

    s.sendto(HELLO.pack(MAGIC, VER, 0x01, mac, 1, 0, 0, 0, 4, 0, b"Wohnzimmer"), dst)
    recv_all()
    s.sendto(INFO.pack(MAGIC, VER, 0x03, 0, 1, 200, 0, 16, bt, b"DualSense"), dst)
    recv_all()
    for btn, dpad in ((0, 2), (0, 0), (0, 8), (0, 0), (1, 0), (0, 0)):
        state(btn, dpad)
        time.sleep(0.15)
        recv_all()
    t0 = time.time()
    while a.hold or time.time() - t0 < 3:
        s.sendto(HEARTBEAT.pack(MAGIC, VER, 0x04, mac, int(time.time() - t0), -40, 0, 0, 1, 120000), dst)
        state()
        recv_all()
        time.sleep(1)
    s.sendto(INFO.pack(MAGIC, VER, 0x03, 0, 0, 200, 0, 16, bt, b"DualSense"), dst)
    print("fertig")


if __name__ == "__main__":
    main()
