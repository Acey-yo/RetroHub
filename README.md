# RetroHub

Retro-Spiele (NES, SNES, N64, PlayStation, Mega Drive, GBA …) laufen in einem Container auf dem
Proxmox-Server – oder auf einem Windows-PC, siehe [RetroHub für Windows](#retrohub-für-windows) –
und werden per Moonlight-Protokoll auf den Fernseher gestreamt. Auf dem TV wählst du
Konsole und Spiel in einer eigenen Oberfläche, die Controller hängen per Bluetooth an einem ESP32 in
Sofanähe statt am Fire TV.

```
 Controller ))) Bluetooth ))) ESP32 (LAN, externe Antenne)
                                 │  UDP 48200: Tasten, Sticks  ▲ Rumble, Spieler-LED
                                 ▼                             │
 ┌──────────────── Proxmox-LXC "retrohub" (HP t740, Vega 8) ───┴──────────────┐
 │ retrohub-inputd  → 4 virtuelle Xbox-360-Pads (uinput)                       │
 │ Sway (headless)  → Chromium-Launcher  /  RetroArch + Cores                  │
 │ Sunshine         → erfasst die Sway-Anzeige, kodiert per VA-API (H.264/HEVC)│
 │ RetroHub-Dienst  → Web-Einstellungen, Bibliothek, Cover, Sitzungssteuerung  │
 └──────────────────────────────────┬───────────────────────────────────────────┘
                                    │  Moonlight-Protokoll (Video/Audio)
                                    ▼
 Fire TV:  RetroHub-App – Spieleauswahl mit großen Covern, Moonlight ist eingebaut
```

## Was drin ist

| Teil | Ordner | Stand |
|---|---|---|
| Server: API, Bibliothek, Cover, Sitzungen, Sunshine-Steuerung | `server/retrohub` | im Simulationsmodus getestet |
| Input-Daemon (ESP32 → virtuelle Gamepads, Rumble, Menü-Navigation) | `server/inputd` | Protokoll mit simuliertem ESP32 getestet |
| Couch-Oberfläche im Stream (gleiche Gestaltung wie die App) | `web/couch` | im Browser getestet (1080p) |
| Einstellungen (Handy/PC) | `web/admin` | im Browser getestet |
| Proxmox-Skripte und Installer | `proxmox/`, `server/install.sh` | geschrieben, **noch nicht auf echter Hardware gelaufen** |
| ESP32-Firmware (Bluepad32) | `firmware/` | wird von GitHub Actions gebaut; Flash-Seite unter acey-yo.github.io/RetroHub |
| Fire-TV-App (Moonlight 12.2 + RetroHub-Startseite, Java) | `tvapp/` | wird von GitHub Actions gebaut und im Release veröffentlicht |
| RetroHub für Windows (Installer, Server, „RetroHub spielen“) | `server/windows/` | wird von GitHub Actions gebaut, auf einem Windows-Runner installiert und geprüft |

## Was du brauchst

- **Server:** HP t740 mit Proxmox VE 8/9. Die Vega-8-Grafik kodiert H.264 und HEVC per VA-API und
  schafft N64/PS1 mit Hochskalierung. Der Server muss im selben Netz wie der Fernseher stehen.
- **Fernseher:** Fire TV mit **Fire OS** (4K Max, 4K Plus, Cube, TVs mit Fire TV). Geräte mit
  **Vega OS** (Fire TV Stick 4K *Select*, neuer Stick HD) können keine Apps nachladen.
  Moonlight brauchst du nicht extra – es steckt in der RetroHub-App.
- **Bluetooth-Empfänger:** ein klassischer ESP32 (nicht S3/C3 – die können kein Bluetooth Classic
  für PlayStation- und Switch-Controller). Empfehlung: **Olimex ESP32-POE-EA** (Ethernet, PoE,
  externe Antenne, ca. 20 €). Günstige Alternative: WT32-ETH01. Ein normales ESP32-DevKit geht auch
  per WLAN.
- **Controller:** DualSense, DualShock 4, Xbox One/Series, Switch Pro, Joy-Con, 8BitDo …

## Installation

### 1. Container auf dem Proxmox-Host anlegen

In der Shell des Proxmox-Hosts (Weboberfläche → Knoten → *Shell*):

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Acey-yo/RetroHub/main/proxmox/create-lxc.sh)"
```

Das Skript fragt Container-ID, Speicher, CPU-Kerne, RAM, Netzwerk und optional einen ROM-Ordner auf
dem Host ab (Enter übernimmt den Vorschlag). Dann lädt es `uinput`, legt udev-Regeln auf dem Host an
(GPU, virtuelle Gamepads), erstellt einen **privilegierten** Debian-13-Container mit durchgereichter
Grafik und `/dev/input`, klont dieses Repository hinein und startet `server/install.sh`. Der
Installer richtet Sway, PipeWire, Sunshine, RetroArch, Chromium, die Cores (vom libretro-Buildbot),
die Fire-TV-App zum Herunterladen und alle Dienste ein. Am Ende stehen Adresse und Root-Passwort in
der Ausgabe; das Sunshine-Passwort liegt in `/etc/retrohub/retrohub.env`. Beim ersten Öffnen der
Einstellungen legst du ein **Passwort** fest (vergessen: `pct exec <ID> -- retrohub-passwd`).

Ohne ROM-Ordner liegen die ROMs im Container unter `/srv/retrohub/roms/<konsole>/`. Ein Ordner auf
dem Host (z. B. eine NAS-Freigabe unter `/mnt/pve/…`) wird nach `/srv/retrohub/roms` eingebunden.

Ohne Rückfragen: `NONINTERACTIVE=1 CTID=150 CORES=6 IP=192.168.40.50/24 GW=192.168.40.1` vor
`bash -c …` setzen.

**Aktualisieren:** auf dem Proxmox-Host `pct exec <ID> -- retrohub-update` – holt den neuesten Stand
von GitHub, führt den Installer erneut aus und lädt App und Firmware neu.

### 2. ROMs und BIOS

Der Container stellt einen Netzwerkordner bereit: unter Windows im Explorer
**`\\<container-ip>\retrohub`** eingeben (Mac: Finder → *Mit Server verbinden* →
`smb://<container-ip>/retrohub`). Benutzer `retrohub`, das Passwort steht in der Ausgabe des
Installers und in den Einstellungen unter *Bibliothek*. Darin liegen `roms`, `bios`, `media`,
`gamelists` und `saves`. Einzelne Spiele lassen sich auch in den Einstellungen hochladen.

Ordnernamen wie bei EmuDeck/ES-DE: `nes`, `snes`, `n64`, `gb`, `gbc`, `gba`, `nds`, `psx`, `psp`,
`mastersystem`, `megadrive` (oder `genesis`), `gamegear`, `dreamcast`, `pcengine`, `atari2600`,
`arcade`. Deine EmuDeck-Sammlung passt also direkt. Mehr-Disc-Spiele als `.m3u`, die einzelnen
`.cue/.bin` werden dann ausgeblendet.

Hast du schon ES-DE-Medien (Cover, Screenshots) und Gamelists, kopiere sie in `media` bzw.
`gamelists` (aus EmuDeck: `Emulation\tools\downloaded_media` bzw. `ES-DE\gamelists`) – RetroHub
übernimmt Cover, Namen und Beschreibungen. Fehlende Cover
lädt *Bibliothek → Fehlende Cover laden* von libretro-thumbnails.

BIOS-Dateien (z. B. `scph5501.bin` für PS1) nach `/srv/retrohub/bios/` – Dateinamen klein
geschrieben, Linux unterscheidet. PCSX ReARMed (Standard für PS1) läuft auch ohne. Mit BIOS lohnt
SwanStation: RetroHub stellt dafür einmalig 3-fache Auflösung und PGXP (weniger wackelnde Polygone)
ein; im RetroArch-Menü änderbar, das bleibt dann. Kernoptionen liegen unter
`/var/lib/retrohub/retroarch/config`.

### 3. RetroHub-App auf den Fire TV

Auf dem Fire TV die App **Downloader** installieren (Amazon Appstore), in den Entwickleroptionen
„Apps unbekannter Herkunft“ für Downloader erlauben und als Adresse
**`<container-ip>/app.apk`** eingeben (z. B. `192.168.178.40/app.apk`; klappt das nicht, `<container-ip>:8787/app.apk`). Eine ältere RetroHub-App vorher
deinstallieren (*Einstellungen → Anwendungen → Installierte Anwendungen verwalten*).

Beim ersten Start sucht die App den Server im Heimnetz und koppelt sich selbst mit Sunshine – keine
PIN nötig (abschaltbar unter *Stream & Moonlight*). Ein Spiel wählen, OK drücken: Der Stream startet
direkt in der App. Spiel beenden (RetroArch-Menü oder Hotkey) bringt dich zurück zur Auswahl.

Bedienung mit Fernbedienung oder Controller am ESP32: Steuerkreuz, **OK/A** spielen, **Menü/Start**
Favorit und Einstellungen, **⏪ ⏩ bzw. L1 R1** springen im Alphabet, **Play/Pause bzw. X** sucht.
Stream-Einstellungen (Auflösung, Bitrate) im Menü; empfohlen: 1080p, 60 FPS, 15–25 Mbit/s im WLAN,
HEVC. Fire TV am besten im 5-GHz-WLAN oder per LAN-Adapter.

Andere Geräte (PC, Handy, Android-TV) gehen weiter mit dem normalen Moonlight: Server **RetroHub**
wählen und die angezeigte PIN in den Einstellungen unter *Stream & Moonlight* eingeben.

### 4. ESP32 flashen

Am Computer in Chrome oder Edge **https://acey-yo.github.io/RetroHub/** öffnen, Board wählen,
*Firmware installieren*. Ethernet-Boards danach ans LAN stecken; bei der WLAN-Variante (jedes
normale ESP32-Board) fragt die Seite direkt nach WLAN-Name und Passwort. Der Empfänger findet
RetroHub per Broadcast und erscheint unter *Controller*. Spätere Firmware-Updates gehen ohne Kabel:
Einstellungen → Controller → *Firmware aktualisieren*. Details und Selbstbauen: [`firmware/README.md`](firmware/README.md).

### 5. Controller koppeln

Wie bei Zigbee2MQTT: In der App **Menü → Controller → Neuen Controller koppeln** (oder in der
Weboberfläche unter *Controller*) öffnet ein Kopplungsfenster für 2 Minuten. Jetzt den Controller in
den Kopplungsmodus bringen – DualSense/DS4: Create bzw. Share halten, dann PS; Xbox: Koppelknopf oben
halten; Switch Pro: Sync-Knopf. Außerhalb des Fensters verbinden sich nur schon gekoppelte Controller.
Auf derselben Seite: Akku (mit Blitz, wenn er am Kabel lädt), Name, fester Spieler, Stick-Totzone, Stick-Empfindlichkeit,
Trigger-Schwelle, Vibrationsstärke und Tastenbelegung je Controller sowie *Controller entfernen*.

## RetroHub für Windows

Ohne Proxmox geht es auch mit einem Windows-PC (Windows 10/11, 64 Bit), der nebenbei ganz normal
benutzt wird. `RetroHub-Setup.exe` liegt in jedem [Release](https://github.com/Acey-yo/RetroHub/releases/latest).
Der Installer ist nicht signiert; Windows warnt deshalb beim Start („Der Computer wurde durch Windows
geschützt“) – dann „Weitere Informationen“ und „Trotzdem ausführen“. Er fragt nach der Art der
Installation:

| Auswahl | Wofür |
|---|---|
| **Server und Spielen** | Der PC stellt die Spiele bereit, streamt zum Fire TV und du kannst auch direkt an ihm spielen |
| **Nur Server** | wie der Proxmox-Container: Spiele bereitstellen, zum Fire TV streamen, ESP32-Empfänger |
| **Nur Spielen** | RetroHub läuft schon woanders (z. B. auf Proxmox) – dieser PC holt die Spiele per Stream |

Was der Installer einrichtet (Server):

- **Spieleordner** (Vorgabe `C:\RetroHub`): `roms\<konsole>`, `bios`, `saves`. Auf Wunsch als
  Netzwerkfreigabe `\\<PC>\RetroHub`, damit du Spiele vom NAS oder einem anderen Rechner kopieren kannst.
- **ViGEmBus**: Treiber für virtuelle Xbox-Controller. Ein Pad gibt es nur, solange ein Controller
  über den ESP32-Empfänger spielt – Spiele auf dem PC sehen sonst keine zusätzlichen Controller.
- **Sunshine** (Streaming zum Fire TV). War Sunshine schon installiert, bleibt dessen Passwort; trag
  es dann in RetroHub unter *Stream → Sunshine-Zugang* ein.
- **RetroArch und die Cores** vom libretro-Buildbot, die Fire-TV-App und die ESP32-Firmware aus dem
  Release, ADB zum Wecken des Fire TV.
- **Firewall**: Web-Oberfläche (TCP 8787, 80) und ESP32-Empfänger (UDP 48200), nur aus dem Heimnetz.
- **Autostart**: RetroHub startet beim Anmelden im Hintergrund (Symbol im Infobereich: Einstellungen,
  Spieleordner, Logs, Beenden). Einstellungen unter `http://localhost:8787/admin/`.

**RetroHub spielen** (Startmenü) zeigt dieselbe Oberfläche wie auf dem Fire TV im Vollbild, bedienbar
mit Controller, Tastatur oder Maus. Läuft der Server auf demselben PC, startet das Spiel direkt; sonst
kommt es per Moonlight (wird mitinstalliert) vom Server, und beim ersten Mal koppelt sich Moonlight
von selbst mit Sunshine. Den Server sucht RetroHub im Heimnetz; über das Menü kannst du ihn wechseln.

Controller, die direkt am PC hängen (Xbox, PlayStation, Switch Pro, 8BitDo – per USB oder Bluetooth),
gehen in der Oberfläche und in den Spielen genauso wie die am ESP32-Empfänger: RetroArch nutzt unter
Windows SDL, dadurch haben alle Controller dieselbe Belegung und dieselben Tastenkombinationen. Kommt
das Spiel per Stream von einem anderen Server, reicht Moonlight die Controller dorthin weiter.

Startmenü außerdem: *RetroHub aktualisieren* (lädt den neuesten Installer, sonst RetroArch und Cores
neu), *RetroHub-Passwort zurücksetzen*, *Spieleordner*. Deinstallieren lässt den Spieleordner stehen.

Unterschiede zum Container: Gestreamt wird der Bildschirm des PCs (Sunshine wählt den Encoder der
Grafikkarte selbst); wer gerade am PC sitzt, sieht das Spiel mit. Der PC muss an, angemeldet und
entsperrt sein – im Energiesparmodus findet ihn der Fire TV nicht, und gesperrt zeigt der Stream nur
den Sperrbildschirm. Wurde ViGEmBus gerade erst
installiert, braucht Windows eventuell einen Neustart, bevor die ESP32-Controller im Spiel ankommen –
die *Übersicht* in den Einstellungen sagt es dann.

## Bedienung

**Auswahl (TV-App und im Stream)** – Tastensymbole nach Position, gilt für Xbox, PlayStation und Switch:

| Taste | Fernbedienung | Wirkung |
|---|---|---|
| Steuerkreuz / linker Stick | Steuerkreuz | Cover wählen; oben in die Konsolen-Filter, rechts an den Rand in die A–Z-Leiste |
| unten (A / Kreuz / B) | OK | Spiel starten bzw. fortsetzen |
| rechts (B / Kreis / A) | Zurück | zurück zu den Filtern, dann zu „Alle“ |
| links (X / Quadrat / Y) | Play/Pause | Suchen mit Bildschirmtastatur: A/OK tippt, Y löscht, R1 Leerzeichen, B schließt, „Fertig“ springt zu den Treffern |
| oben (Y / Dreieck / X) | – | Favorit an/aus |
| L1 / R1 | ⏪ / ⏩ | zum vorherigen/nächsten Anfangsbuchstaben |
| Start, Home | Menü ☰ | Menü (Favorit, laufendes Spiel beenden, Stream-Einstellungen …) |

**Im Spiel: PS- bzw. Home-Taste kurz drücken** öffnet das RetroHub-Menü über dem Bild, das Spiel
pausiert: Weiterspielen, Spielstand speichern, Spielstand laden (die letzten drei mit Vorschaubild),
RetroArch-Menü, Spiel beenden – daneben alle Controller mit Akku und ob sie gerade laden. B oder nochmal
PS schließt es. Fällt ein Akku unter 15 %, blendet die App oben rechts kurz einen Hinweis ein.
Ob ein Controller lädt, melden PlayStation- und Switch-Controller (ab Empfänger-Firmware 1.5).

**Hotkeys im Spiel** (Select gedrückt halten, umstellbar auf Home):

| Kombination | Wirkung |
|---|---|
| Select + Start | Spiel beenden (zweimal drücken) – speichert automatisch |
| Select + linke Taste (X / Quadrat / Y) | RetroArch-Menü |
| Select + R1 / L1 | Spielstand speichern / laden |
| Select + R2 | Vorspulen |

Spiel beenden heißt in der TV-App: Stream endet, du bist wieder in der Auswahl. Wer lieber im
Stream bleibt, schaltet *Nach Spielende zurück zur Spieleauswahl im Stream* ein.

## Einstellungen

`http://<container-ip>:8787/admin/` – fürs Handy gebaut:

- **Übersicht:** Zustandsprüfung (GPU, Encoder, uinput, RetroArch, Cores, Sunshine, Input-Dienst),
  laufendes Spiel beenden.
- **Bibliothek:** Scan, Cover laden, Konsolen an/aus, Emulator-Core je Konsole, ROM-Upload,
  Cover ersetzen, BIOS-Status.
- **Controller:** Kopplungsfenster, alle Controller mit Akku, Profil je Controller (Name, Spieler,
  Totzone, Empfindlichkeit, Trigger-Schwelle, Vibration, Tastenbelegung), entfernen, ESP32-Empfänger
  mit Funk-Laufzeit und Firmware-Update übers Netz.
- **Smart Home:** Home Assistant über MQTT (Status, Spiel, „Spielt“, Akku, „Verbunden“ und „lädt“ je
  Controller, Ereignis *Akku-Warnung* – auch schon beim Einschalten –, Tasten *Spiel beenden*,
  *Controller koppeln*, *Fernseher einschalten*) und Fire TV
  wecken: Controller einschalten → Fire TV und Fernseher gehen an, die RetroHub-App startet.
- **Stream & Moonlight:** Geräte koppeln/entkoppeln, automatisches Koppeln der App, Auflösung, FPS, Encoder, HEVC, Bitrate.
- **Emulation:** Bildfilter (Röhren-TV, LCD), Seitenverhältnis, Run-Ahead, Spielstände, Hotkeys.
- **System:** Ordner, Protokolle.

## Sicherheit

- Die Einstellungen sind per Passwort geschützt (scrypt-Hash, Sitzung 30 Tage, Bremse nach fünf
  Fehlversuchen). Die Couch-API (Spiele anzeigen und starten)
  ist im LAN offen, damit die TV-App ohne Anmeldung läuft. Für Zugriff von außen RetroHub hinter
  Traefik mit Pocket-ID-Forward-Auth legen – nur `/admin` schützen, `/couch`, `/api`, `/ws` und
  `/shared` müssen für die TV-App erreichbar bleiben.
- Der Container ist **privilegiert** (nötig für virtuelle Gamepads und die udev-Datenbank des Hosts)
  und die udev-Regel macht `/dev/uinput` und den Render-Node auf dem Host für alle Benutzer
  zugänglich. Auf einem Proxmox-Host ohne weitere Benutzerkonten ist das vertretbar, sollte aber
  bewusst sein.
- Bluepad32/BTstack sind für private Nutzung frei; für kommerzielle Produkte braucht BTstack eine
  Lizenz.

## Grenzen und offene Punkte

- **Nicht auf echter Hardware erprobt.** Getestet wurden Backend-Abläufe (Stream starten, Spiel aus
  der TV-App vormerken, zurück zum Launcher, Stream beenden) mit Platzhalter-Prozessen, das
  UDP-Protokoll mit einem simulierten ESP32, die Oberflächen im Browser und der Firmware-Build.
  Der erste echte Lauf auf dem t740 ist der eigentliche Test – Protokolle stehen unter *System*.
- **VIDAA (Hisense):** dort gibt es kein Moonlight. Plan für Phase 3: Browser-Client
  (Moonlight-Web per WebRTC) plus Couch-Oberfläche im VIDAA-Browser. Weil die Controller am ESP32
  hängen, muss der Fernseher dafür nur Video abspielen. Ob der VIDAA-Browser WebCodecs/WebRTC
  ausreichend kann, muss am Gerät geprüft werden.
- Ein Spieler-Stream gleichzeitig (eine Sway-Anzeige). Mehrere Fernseher parallel bräuchten Wolf
  (Games on Whales) statt Sunshine.

## Projektstruktur

```
proxmox/            create-lxc.sh, update-lxc.sh (laufen auf dem Proxmox-Host)
site/               Flash-Seite für den ESP32 (GitHub Pages)
.github/workflows/  baut APK und Firmware, Release bei Tags, Flash-Seite
server/
  install.sh        Installer im Container
  windows/          RetroHub für Windows: Installer (Inno Setup), Einrichtung, Starter, Player
  retrohub/         Python-Dienst (FastAPI)
  inputd/           Input-Daemon (läuft als root)
  bin/              retrohub-session (von Sunshine gestartet)
  deploy/           systemd-Units, Sway-Konfiguration, udev-Regel, RetroArch-Autoconfig
  tools/            fake_esp32.py – ESP32-Simulator zum Testen
web/couch           Spieleauswahl im Stream (wie die App)
web/admin           Einstellungen
firmware/           ESP32-Firmware (ESP-IDF 5.4 + Bluepad32 4.2.0)
tvapp/              Fire-TV-App (Moonlight + RetroHub-Startseite)
docs/PROTOKOLL.md   UDP-Protokoll ESP32 ↔ Server
```

## Fehlersuche

| Problem | Prüfen |
|---|---|
| App oder Moonlight findet den Server nicht | Sunshine läuft? `systemctl --user status retrohub-sunshine` als Benutzer retrohub; Ports 47984–48010 im LAN offen |
| Schwarzes Bild | `journalctl --user -u retrohub-sway` – Render-Node vorhanden? `vainfo --display drm --device /dev/dri/renderD128` |
| Ruckeln | Unter *Übersicht* muss „Hardware-Encoder (VA-API)“ grün sein; Bitrate senken; Fire TV per 5 GHz |
| Controller reagiert im Spiel nicht | *Controller*: ist ein Spieler zugewiesen? `ls /run/udev/data | head` im Container (udev-Brücke aktiv?) |
| ESP32 taucht nicht auf | Serielle Konsole: `idf.py monitor`; Broadcast im LAN erlaubt? Sonst Server-IP in der Firmware fest eintragen |

## Lizenzen

Die Fire-TV-App baut auf [Moonlight](https://github.com/moonlight-stream/moonlight-android) auf und
steht deshalb unter der GPLv3 (Details in [`tvapp/README.md`](tvapp/README.md)). Archivo: SIL Open
Font License. Bluepad32/BTstack: siehe [`firmware/README.md`](firmware/README.md).
