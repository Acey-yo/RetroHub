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
5. Ab Firmware 1.4: **KNOWN** mit allen gekoppelten Controllern nach dem Anmelden, bei jeder
   Änderung und sonst alle 10 s.
6. Server → ESP32: **PLAYER** (Spielernummer + Lichtfarbe), **RUMBLE**, **CMD**, **FORGET_ONE**.

## Pakete ESP32 → Server

| Typ | Name | Größe | Inhalt nach dem Kopf |
|---|---|---|---|
| 0x01 | HELLO | 40 | MAC[6], Firmware[3], Link (0 = Ethernet, 1 = WLAN), max. Controller, Flags, Name[24] |
| 0x02 | STATE | 24 | seq u16, Index u8, Flags u8 (bit0 verbunden), Steuerkreuz u8, Sondertasten u8, Tasten u16, LX/LY/RX/RY i16 (−512…511), Bremse/Gas u16 (0…1023) |
| 0x03 | INFO | 48 | Index u8, verbunden u8, Akku u8 (0 = unbekannt, 1 = leer … 255 = voll, wie Bluepad32), Strom u8 (ab Firmware 1.5: 0 = unbekannt, 1 = Akku, 2 = lädt, 3 = voll am Kabel – nur PlayStation- und Switch-Controller), Controller-Typ u16 (Bluepad32), BT-Adresse[6], Modell[32] |
| 0x04 | HEARTBEAT | 22 | MAC[6], Laufzeit s u32, RSSI i8, Link u8, Flags u8, Anzahl verbunden u8, freier Heap u32 |
| 0x05 | PONG | 8 | Antwort auf PING mit demselben Token u32 (ab Firmware 1.2) |
| 0x07 | KNOWN | 104 | Anzahl u8, reserviert u8, Restzeit des Kopplungsfensters in s u16 (0 = geschlossen), BT-Adressen[16][6] – ab Firmware 1.4 |
| 0x06 | OTA_STATUS | 12 | Zustand u8 (0 ruht, 1 lädt, 2 fertig – startet neu, 3 Fehler), Prozent u8, HTTP-Status u16, Fehlercode i32 (−1 Server nicht erreichbar, −2 ungültige Antwort/HTTP-Fehler, −3 Download abgebrochen, sonst esp_err_t) – ab Firmware 1.3 |

Flags: bit0 Kopplungsfenster offen, bit1 neue Controller gesperrt.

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
| 0x87 | FORGET_ONE | 12 | BT-Adresse[6], reserviert u16 – diesen Controller entkoppeln: Schlüssel (Classic und BLE) löschen, trennen, aus der Liste nehmen (ab Firmware 1.4) |

Befehle: 1 Kopplungsfenster öffnen (Arg 1) / schließen (Arg 0), 3 alle Kopplungen löschen,
4 Controller trennen (Arg = Index), 5 Neustart.

## Kopplungsfenster (ab Firmware 1.4)

Wie bei Zigbee2MQTT: Neue Controller verbinden sich nur, solange ein Kopplungsfenster offen ist.
Bereits gekoppelte Controller verbinden sich immer. Nach dem Start ist das Fenster geschlossen.
Der Server öffnet es mit CMD 1/1 (Weboberfläche oder App, 30 bis 300 s) und schließt es mit
CMD 1/0. Der ESP32 schließt es spätestens nach 5 Minuten selbst, auch wenn der Server sich nicht
mehr meldet. Bis Firmware 1.3 war „neue Controller erlauben“ ein dauerhafter Schalter.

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

Der Input-Daemon bietet unter `/run/retrohub/inputd.sock` (Windows: TCP `127.0.0.1:48201`) JSON-Zeilen an:

- ausgehend: `{"type":"status","esp32":[…],"pads":[…],"capture":false}` (je ESP32 auch `known` und
  `pairing_left`), `{"type":"nav","action":"up|down|left|right|a|b|x|y|l1|r1|start|select|home","pad":1}`,
  `{"type":"home_tap","pad":1,"bt_addr":"aa:bb:…"}` (PS-/Home-Taste kurz und allein gedrückt, nur im Spiel)
- eingehend: `{"cmd":"config","allow_new":false,"nav":true,"deadzone":0.12,"fixed_slots":{"aa:bb:…":1},
  "profiles":{"aa:bb:…":{"remap":{"a":"b"},"deadzone":0.12,"sensitivity":1.0,"trigger":0.0,"rumble":100}},
  "capture":false}`,
  `{"cmd":"esp32","id":"<mac>","action":"allow_new|deny_new|forget|reboot|disconnect|ota","index":0}`,
  `{"cmd":"forget_controller","bt_addr":"aa:bb:…"}`, `{"cmd":"rumble_test","pad":1}` oder
  `{"cmd":"rumble_test","bt_addr":"aa:bb:…","rumble":50}`

Profile wirken im Input-Daemon, bevor ein Wert an das virtuelle Gamepad geht: runde Totzone mit
Streckung des restlichen Wegs, Empfindlichkeit als Verstärkung (begrenzt auf Vollausschlag),
Trigger-Schwelle für L2/R2 (analog und digital), Tastenbelegung (die PS-/Home-Taste bleibt fest)
und Vibrationsstärke. `capture` = RetroHub-Menü im Spiel ist offen: Eingaben gehen nur an die
Navigation, das Spiel bekommt nichts; danach erst wieder, wenn alle Tasten losgelassen sind.

## RetroHub-Menü im Spiel

1. Der Input-Daemon meldet `home_tap`. Läuft ein Spiel, pausiert der Server RetroArch
   (Netzwerkbefehl `PAUSE_TOGGLE` an 127.0.0.1:55355, vorher `GET_STATUS`) und schaltet `capture` ein.
2. Ereignis `{"type":"overlay","open":true,"game":{…},"has_state":true}` an alle Clients.
   Die TV-App legt das Menü über den Stream und bestätigt mit `POST /api/tv/overlay {"action":"shown"}`.
   Bestätigt keine App innerhalb von 3 s, läuft das Spiel weiter.
3. Aktionen: `POST /api/tv/overlay` mit `save` (`SAVE_STATE`, Menü bleibt offen), `load`
   (`LOAD_STATE`, mit `"slot": n` dann `LOAD_STATE_SLOT n`; danach weiter), `menu` (weiter, dann
   `MENU_TOGGLE`), `quit` (Spiel beenden – die App fragt vorher „Wirklich beenden?“; der Server
   schickt `QUIT` zweimal, weil RetroArch mit `quit_press_twice` sonst noch eine Bestätigung am
   Controller will), `close`.
4. Das Ereignis enthält `states`: die letzten drei Spielstände `{"slot","time","thumb","v"}`,
   und `autosave` (ob RetroArch beim Beenden automatisch sichert – für den Text der Nachfrage).
   Vorschaubild: `GET /api/tv/overlay/states/<slot>/thumb` (RetroArch schreibt es mit
   `savestate_thumbnail_enable`).

Weitere Ereignisse an die Clients: `{"type":"battery_low","name","battery","pad"}` (einmal unter
15 %, erst über 25 % wieder, nicht am Ladekabel), `{"type":"pairing",…}`, `{"type":"controller_new",…}`.

## Home Assistant (MQTT)

Discovery unter `homeassistant/…`, Zustand unter `retrohub/state` (`status`, `playing`, `game`,
`system`, `game_id`), je Controller `retrohub/controller/<adresse ohne :>` (`battery`,
`connected`, `player`, `charging`, `cable`), Verfügbarkeit `retrohub/status` (online/offline, letzter Wille).
Alle Entitäten gehören zum einen Gerät „RetroHub“, auch die der Controller („<Name> Akku“,
„<Name> verbunden“, „<Name> Spieler“, „<Name> lädt“ – Letzteres nur bei Controllern, die das melden;
Discovery unter `homeassistant/<typ>/retrohub/<adresse>_<wert>`).
Ereignis „Akku-Warnung“ (`event.retrohub_akku_warnung`, Typ `akku_niedrig`, Thema
`retrohub/event/battery`, ohne retain): sobald ein Controller beim Spielen die Schwelle
`homeassistant.battery_alert` (Standard 10 %) erreicht oder schon so leer eingeschaltet wird.
Attribute `controller`, `akku`, `spieler`, `bt_addr`. Nicht am Ladekabel; erneut erst, wenn er aus war,
geladen hat oder 10 Punkte darüber lag, und höchstens alle 5 Minuten.
Bis 0.5.0 war jeder Controller ein eigenes Gerät – diese alten Einträge löscht RetroHub selbst.
Befehle: `retrohub/command/stop`, `…/pairing`, `…/wake`. Startet Home Assistant neu
(`homeassistant/status` = online), sendet RetroHub alles erneut.

## Weboberfläche: Anmeldung

Passwort statt Token: `GET /api/auth` (Zustand), `POST /api/auth/setup` (erstes Passwort; gab es ein
Token, muss es einmal mit), `POST /api/auth/login`, `POST /api/auth/logout`, `POST /api/auth/password`.
Sitzung als Cookie `retrohub_session` (HttpOnly, 30 Tage). Passwort vergessen: `retrohub-passwd`.

## Fire TV wecken

Schaltet sich ein Controller ein, während keine RetroHub-App verbunden ist (auch wenn noch ein Spiel
läuft, weil der Fire TV mitten im Spiel ausging), ruft der Server per ADB `input keyevent KEYCODE_WAKEUP`, dann `KEYCODE_HOME` (erst das löst
HDMI-CEC „One Touch Play“ aus, sonst bleibt der Fernseher aus) und `am start -n
de.retrohub.tv/de.retrohub.tv.LauncherActivity` auf (höchstens einmal pro Minute).

## Hängender Stream

Moonlight schließt sein Streaming-Fenster selbst, wenn der Stream endet. Bleibt es stehen, kommt man
mit dem Controller nicht heraus (er steuert das Spiel, nicht den Fire TV). Die App schließt es dann
selbst: wenn der Server 8 s lang `stream_active: false` meldet (frühestens 30 s nach dem Start) oder
wenn Moonlight eine Fehlermeldung zeigt, die 6 s lang niemand bestätigt (Moonlight-Patch:
Broadcast `de.retrohub.tv.STREAM_ERROR`; die Meldung erscheint danach auf der Startseite).
Vor einem neuen Spielstart wartet die App, bis Sunshine den vorigen Stream ganz beendet hat
(`currentgame` = 0, notfalls `/cancel`), und meldet den Spielwunsch dann erneut an. Ein
`/api/stream/stop` nach dem Ende (Sunshines „undo“) lässt einen neuen Spielwunsch stehen.

## Controller-Verwaltung (HTTP)

`GET /api/tv/controllers` liefert alle je gekoppelten Controller mit Name, Modell, Akku (Prozent),
`charge` (`battery`/`charging`/`full` oder null), Spieler, Empfänger und Profil sowie den Zustand des Kopplungsfensters. Gespeichert in
`data/controllers.json`. Ändern: `POST …/pairing {"open":true,"seconds":120}`,
`PUT /api/tv/controllers/<Adresse> {"name","profile","reset_profile","set_slot","slot"}`,
`DELETE /api/tv/controllers/<Adresse>`, `POST …/<Adresse>/rumble`. Dieselben Wege gibt es unter
`/api/controllers/…` mit Admin-Token; die `/api/tv/…`-Varianten nur aus dem Heimnetz.

`server/tools/fake_esp32.py` simuliert einen Empfänger mit Controllern (`--pair-new` koppelt einen
zweiten, sobald das Fenster offen ist; `--control PORT` nimmt Testbefehle wie `tap home` an).
