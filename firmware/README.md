# ESP32-Bluetooth-Empfänger

Der ESP32 nimmt die Controller per Bluetooth an (Bluepad32) und schickt die Eingaben per UDP an
RetroHub. Ethernet ist empfohlen: Bluetooth und WLAN teilen sich beim ESP32 eine Funkeinheit, mit
Kabel hat Bluetooth die Antenne für sich.

## Am einfachsten: im Browser

Chrome oder Edge am Computer, **https://acey-yo.github.io/RetroHub/** öffnen, Board wählen und
*Firmware installieren* klicken. Die Seite wird bei jedem Push automatisch neu gebaut.

## Updates ohne Kabel (ab Firmware 1.3)

Ab Firmware 1.3 aktualisiert sich der ESP32 übers Netzwerk: In den RetroHub-Einstellungen unter
**Controller** erscheint beim Empfänger *Firmware aktualisieren*, sobald der Server eine neuere
Firmware hat (die kommt mit `retrohub-update`). Der ESP32 lädt sie vom Server, startet neu und
behält WLAN-Daten und Kopplungen. Startet die neue Firmware nicht sauber, nimmt er nach drei Minuten
automatisch wieder die alte.

Von 1.2 oder älter einmal per USB über die Flash-Seite auf 1.3 bringen (neue Partitionstabelle mit
zwei Firmware-Bereichen). Die Frage nach dem Löschen mit **Nein** beantworten, dann bleiben WLAN und
Kopplungen erhalten.

## Fertige Firmware per Datei

Im [neuesten Release](https://github.com/Acey-yo/RetroHub/releases/latest) und in `prebuilt/`
liegen komplette Abbilder (Bootloader + Partitionen + App, ab Adresse 0x0):

| Datei | Board |
|---|---|
| `retrohub-esp32-olimex-poe.bin` | Olimex ESP32-POE, ESP32-POE-ISO, jeweils auch -EA (externe Antenne) |
| `retrohub-esp32-wt32-eth01.bin` | WT32-ETH01 (braucht einen USB-Seriell-Adapter) |
| `retrohub-esp32-wifi.bin` | jedes ESP32-Board ohne Ethernet (ESP32-DevKit, WROOM-32) – WLAN |

Alle finden den Server automatisch. Die WLAN-Variante richtest du am einfachsten über die Flash-Seite
ein: Nach dem Flashen fragt sie nach WLAN-Name und Passwort (Improv Serial) und speichert sie auf
dem ESP32. Zum Ändern die Flash-Seite erneut öffnen, verbinden und *WLAN ändern* wählen.

ESP32-S3/C3/C6 funktionieren nicht für PlayStation- und Switch-Controller (kein Bluetooth Classic).

Aufspielen per Datei:

- **Im Browser:** Chrome/Edge, Espressif-Web-Flasher (esptool-js) öffnen, verbinden, Datei mit
  Adresse `0x0` flashen.
- **Per Kommandozeile:** `pip install esptool` und dann
  `esptool --chip esp32 write_flash 0x0 prebuilt/retrohub-esp32-olimex-poe.bin`

Das komplette Abbild ab 0x0 überschreibt auch die gespeicherten WLAN-Daten und Kopplungen. Wer sie
behalten will, flasht die Einzelteile aus dem Release: `-bootloader.bin` an 0x1000,
`-partitions.bin` an 0x8000, `-otadata.bin` an 0xF000 und `-app.bin` an 0x20000.

Beim Olimex-Board während des Flashens das Netzwerkkabel ziehen, falls es per PoE versorgt wird
(die Version ohne „ISO“ ist nicht galvanisch getrennt).

## Selbst bauen (z. B. für WLAN)

Voraussetzung: ESP-IDF **5.4** (Bluepad32 4.2.0 ist dafür freigegeben).

```bash
./setup.sh                      # holt Bluepad32 4.2.0 + BTstack und bindet es ein
idf.py set-target esp32
idf.py menuconfig               # „RetroHub Empfänger“: Name, Netzwerk, WLAN, Server-IP
idf.py build flash monitor
```

Menüpunkte unter *RetroHub Empfänger*:

- **Netzwerk:** Olimex ESP32-POE, WT32-ETH01 oder nur WLAN
- **WLAN-Name/Passwort:** bei Ethernet als Rückfall, wenn nach 12 s kein Link da ist
- **Server-IP:** leer lassen = automatische Suche per Broadcast; nur nötig, wenn Broadcasts im
  Netz gefiltert werden (z. B. getrennte VLANs)

Der GitHub-Workflow `.github/workflows/build.yml` baut beide Ethernet-Varianten automatisch.

## Controller koppeln

Ab Firmware 1.4 nur bei offenem Kopplungsfenster (wie bei Zigbee2MQTT): in der TV-App
*Menü → Controller → Neuen Controller koppeln* oder in der Weboberfläche unter *Controller*. Das
Fenster schließt nach 2 Minuten, spätestens nach 5 Minuten auch ohne Server, und ist nach einem
Neustart des ESP32 zu. Dann den Controller in den Kopplungsmodus bringen, der ESP32 verbindet sich von selbst:

- DualSense / DualShock 4: Create bzw. Share + PS gedrückt halten, bis das Licht blinkt
- Xbox One/Series (Bluetooth-Modell): Pair-Taste oben am Controller halten
- Switch Pro: Sync-Taste neben dem USB-C-Anschluss
- Joy-Con: Sync-Taste an der Schiene

Danach reicht beim nächsten Mal die PS/Xbox/Home-Taste. Die Spielernummer zeigt der Controller über
Lichtleiste bzw. Spieler-LEDs, sobald RetroHub ihn einem Slot zugewiesen hat. Unter *Controller* in
den Einstellungen und in der App lassen sich einzelne Controller entfernen (Firmware 1.4) und am
Empfänger alle Kopplungen löschen.

## Antenne und Aufstellung

Den Empfänger in Sichtweite zum Sofa stellen, nicht hinter den Fernseher oder in einen
Metallschrank. Die externe Antenne der -EA-Boards senkrecht ausrichten. Ein Gehäuse lässt sich
leicht drucken – Platinenmaß Olimex ESP32-POE-ISO: 98 × 28 mm.
