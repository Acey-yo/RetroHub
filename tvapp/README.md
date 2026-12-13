# RetroHub für Fire TV

Eine App für alles: Spieleauswahl mit großen Covern und eingebautes Moonlight für den Stream.

- **Startseite:** Hintergrund in den Farben des gewählten Spiels, Glas-Optik, große Cover im Raster,
  Filter nach Konsole, Favoriten und *Zuletzt gespielt*, Suche mit eigener Bildschirmtastatur
  (geht auch mit dem Controller), A–Z-Leiste rechts.
- **Controller:** *Menü → Controller* – neue Controller koppeln (Kopplungsfenster), entfernen, Akku,
  und je Controller Spieler, Stick-Totzone, Stick-Empfindlichkeit, Trigger-Schwelle, Vibration und
  Tastenbelegung.
- **Menü im Spiel:** PS- bzw. Home-Taste kurz drücken – Spiel pausiert, Menü über dem Stream mit
  Spielstand speichern/laden, RetroArch-Menü, Spiel beenden und Akku aller Controller.
- **Stream:** Moonlight 12.2 ist eingebaut. OK auf einem Spiel startet den Stream direkt; läuft das
  Spiel noch (Stream nur getrennt), wird es fortgesetzt statt neu gestartet.
- **Koppeln:** automatisch beim ersten Start – die App erzeugt eine PIN und RetroHub trägt sie in
  Sunshine ein. Ist das in den Einstellungen abgeschaltet, zeigt die App die PIN zum Eintippen.
- **Bedienung:** Fernbedienung oder Controller am ESP32 (die Navigation kommt dann über den Server).

| Taste | Fernbedienung | Controller |
|---|---|---|
| Spielen / Fortsetzen | OK | A |
| Zurück | Zurück | B |
| Menü (Favorit, Stream-Einstellungen, Server, Neu koppeln) | Menü ☰ | Start |
| Im Alphabet springen | ⏪ ⏩ | L1 R1 |
| Suchen (Tastatur: OK tippt, Y löscht, Zurück schließt) | Play/Pause | X |
| Menü im Spiel | – | PS / Home kurz |
| Favorit | – | Y |

## Installieren

1. Alte RetroHub-App deinstallieren, falls vorhanden (andere Signatur):
   *Einstellungen → Anwendungen → Installierte Anwendungen verwalten → RetroHub → Deinstallieren*.
2. App **Downloader** aus dem Amazon Appstore, in den Entwickleroptionen „Apps unbekannter Herkunft“
   für Downloader erlauben (Entwickleroptionen erscheinen nach 7× Tippen auf
   *Mein Fire TV → Info → Name des Geräts*).
3. In Downloader **`<container-ip>/app.apk`** eingeben (oder `<container-ip>:8787/app.apk`).
   Direkt von GitHub: `https://github.com/Acey-yo/RetroHub/releases/latest/download/retrohub-tv.apk`

Das separate Moonlight aus dem Appstore wird nicht mehr gebraucht und kann weg.

## Aufbau

Die App ist eine Produkt-Variante (`retrohub`) von
[moonlight-android](https://github.com/moonlight-stream/moonlight-android). Moonlight selbst bleibt
unverändert; dazu kommen nur:

| Datei | Zweck |
|---|---|
| `MOONLIGHT_VERSION` | welcher Moonlight-Stand (Git-Tag) gebaut wird |
| `src/` | Code und Ressourcen der Variante (wird nach `app/src/retrohub` kopiert) |
| `src/java/de/retrohub/tv/LauncherActivity.java` | Startseite: Raster, Filter, Suche, A–Z, Menü |
| `src/java/de/retrohub/tv/MoonlightLink.java` | Sunshine-Rechner anlegen, koppeln, Stream starten |
| `src/java/de/retrohub/tv/ImageLoader.java` | Cover laden (Speicher- und Platten-Cache, neueste zuerst) |
| `src/java/de/retrohub/tv/NavSocket.java` | Controller-Navigation und Statusmeldungen vom Server |
| `src/java/de/retrohub/tv/ServerLink.java` | eine Verbindung für die ganze App (auch während des Streams) |
| `src/java/de/retrohub/tv/OnScreenKeyboard.java` | Bildschirmtastatur für die Suche |
| `src/java/de/retrohub/tv/ControllersActivity.java` | Controller-Seite: koppeln, entfernen, Akku, Profile |
| `src/java/de/retrohub/tv/GameMenu.java` | Menü im Spiel (PS-Taste) über dem Stream |
| `tools/make_icons.py` | App-Symbol aus `drawable-nodpi/rh_launcher_*.png` (randlos, als PNG in `drawable-*`) |
| `patch_moonlight.py` | trägt Variante, App-ID `de.retrohub.tv`, Signatur und Leanback ein |
| `build.sh` | holt Moonlight, baut die Variante, legt `out/retrohub-tv.apk` ab |
| `retrohub.keystore` | feste Signatur, damit Updates ohne Deinstallation klappen |

Moonlights eigene Computer-Ansicht ist über *Menü → Moonlight-Ansicht* erreichbar.

## Selbst bauen

GitHub Actions baut die APK bei jedem Push (Workflow `build.yml`, Job `tvapp`). Lokal:

```bash
# JDK 17+, Android SDK (ANDROID_HOME), git, Python 3 – NDK und Plattform lädt Gradle selbst
./tvapp/build.sh
# Ergebnis: tvapp/out/retrohub-tv.apk
```

## Lizenz

Moonlight steht unter der GPLv3, deshalb gilt die GPLv3 auch für die gebaute App. Der vollständige
Quelltext sind dieser Ordner und der Moonlight-Stand aus `MOONLIGHT_VERSION`. Die Schrift Archivo
steht unter der SIL Open Font License (`src/assets/fonts/OFL-Archivo.txt`).
