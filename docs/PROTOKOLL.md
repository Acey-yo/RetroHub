# UDP-Protokoll ESP32 ↔ RetroHub

Port **48200/UDP** am Server. Alle Werte Little Endian, Strukturen ohne Füllbytes.
Kopf jedes Pakets (4 Bytes): `'R' 'H'`, Version `1`, Typ.

## Ablauf

1. Der ESP32 schickt alle 2 s **HELLO** an `255.255.255.255:48200` (und an eine fest eingestellte IP).
2. Der Server antwortet mit **ACK**. Ab dann spricht der ESP32 den Server direkt an.
3. Jede Sekunde **HEARTBEAT**, der Server antwortet jeweils mit ACK. Bleibt das ACK 5 s aus, sucht
   der ESP32 erneut per Broadcast; umgekehrt gibt der Server nach 5 s Stille die Gamepads frei.
4. Controller: **INFO** bei Verbinden/Trennen/Akkuänderung, **STATE** bei jeder Änderung und
   spätestens alle 100 ms (gleicht Paketverlust aus).
5. Server → ESP32: **PLAYER** (Spielernummer + Lichtfarbe), **RUMBLE**, **CMD**.

## Pakete ESP32 → Server

| Typ | Name | Größe | Inhalt nach dem Kopf |
|---|---|---|---|
| 0x01 | HELLO | 40 | MAC[6], Firmware[3], Link (0 = Ethernet, 1 = WLAN), max. Controller, Flags, Name[24] |
| 0x02 | STATE | 24 | seq u16, Index u8, Flags u8 (bit0 verbunden), Steuerkreuz u8, Sondertasten u8, Tasten u16, LX/LY/RX/RY i16 (−512…511), Bremse/Gas u16 (0…1023) |
| 0x03 | INFO | 48 | Index u8, verbunden u8, Akku u8 (0…254, 255 = unbekannt), reserviert u8, Controller-Typ u16 (Bluepad32), BT-Adresse[6], Modell[32] |
| 0x04 | HEARTBEAT | 22 | MAC[6], Laufzeit s u32, RSSI i8, Link u8, Flags u8, Anzahl verbunden u8, freier Heap u32 |
| 0x05 | PONG | 8 | Antwort auf PING mit demselben Token u32 (ab Firmware 1.2) |
| 0x06 | OTA_STATUS | 12 | Zustand u8 (0 ruht, 1 lädt, 2 fertig – startet neu, 3 Fehler), Prozent u8, HTTP-Status u16, Fehlercode i32 (−1 Server nicht erreichbar, −2 ungültige Antwort/HTTP-Fehler, −3 Download abgebrochen, sonst esp_err_t) – ab Firmware 1.3 |

Flags: bit0 Kopplungsmodus, bit1 neue Controller gesperrt.

Bitmasken (wie Bluepad32):
- Steuerkreuz: hoch 1, runter 2, rechts 4, links 8
- Tasten: A 1, B 2, X 4, Y 8, L1 16, R1 32, L2 64, R2 128, L3 256, R3 512 (A = untere Taste usw., nach Position)
- Sondertasten: System 1, Select 2, Start 4, Capture 8

## Pakete Server → ESP32

| Typ | Name | Größe | Inhalt |
|---|---|---|---|
| 0x81 | ACK | 8 | Server-Port u16, Flags u8, reserviert u8 |
| 0x82 | RUMBLE | 10 | Index u8, schwach u8, stark u8, reserviert u8, Dauer ms u16 |
| 0x83 | PLAYER | 9 | Index u8, Spieler u8 (0 = keiner), R, G, B |
| 0x84 | CMD | 6 | Befehl u8, Argument u8 |
| 0x85 | PING | 8 | Token u32 (Server-Zeit in ms); der ESP32 antwortet sofort mit PONG – so misst der Server die Funk-Laufzeit |
| 0x86 | OTA | 8 | HTTP-Port u16, reserviert u16 – Firmware-Update starten (ab Firmware 1.3) |

Befehle: 1 neue Controller erlauben (Arg 1) / sperren (Arg 0), 3 alle Kopplungen löschen,
4 Controller trennen (Arg = Index), 5 Neustart.

## Firmware-Update übers Netzwerk (ab Firmware 1.3)

1. Der Server schickt OTA mit seinem HTTP-Port an den ESP32.
2. Der ESP32 lädt `http://<Absender-IP des OTA-Pakets>:<Port>/download/retrohub-esp32-<Board>-app.bin`
   (Board: `olimex-poe`, `wt32-eth01` oder `wifi`) in die freie App-Partition und meldet den
   Fortschritt mit OTA_STATUS (etwa jede Sekunde).
3. Ist das Abbild vollständig und gültig, setzt er die neue Partition als Startpartition,
   meldet „fertig“ und startet neu.
4. Die neue Firmware startet „auf Probe“: Erst wenn der Server mit ACK antwortet, gilt sie als
   gut. Kommt innerhalb von 3 Minuten kein ACK, startet der ESP32 neu und der Bootloader nimmt
   automatisch wieder die alte Firmware.

Die Partitionstabelle (`firmware/partitions.csv`) hat dafür zwei App-Bereiche zu je 1,75 MB.
Firmware vor 1.3 hatte nur einen – auf 1.3 muss deshalb einmal per USB geflasht werden.

## Server-intern

Der Input-Daemon bietet unter `/run/retrohub/inputd.sock` JSON-Zeilen an:

- ausgehend: `{"type":"status","esp32":[…],"pads":[…]}`, `{"type":"nav","action":"up|down|left|right|a|b|x|y|l1|r1|start|select|home","pad":1}`
- eingehend: `{"cmd":"config","allow_new":true,"nav":true,"deadzone":0.12,"fixed_slots":{"aa:bb:…":1}}`,
  `{"cmd":"esp32","id":"<mac>","action":"allow_new|deny_new|forget|reboot|disconnect","index":0}`,
  `{"cmd":"rumble_test","pad":1}`

`server/tools/fake_esp32.py` simuliert einen Empfänger mit einem Controller.
