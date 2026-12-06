# RetroHub für Fire TV

Kleine Android-TV-App: zeigt die Couch-Oberfläche des RetroHub-Servers im Vollbild und übergibt beim
Spielstart an **Moonlight**. Dafür nutzt sie Moonlights offene Shortcut-Schnittstelle
(`com.limelight.ShortcutTrampoline` mit den Extras `Name` = Servername und `AppName` = App) –
Moonlight verbindet sich dann ohne Umweg in den Stream. Endet das Spiel, endet der Stream und du bist
zurück in RetroHub.

Voraussetzungen auf dem Fire TV:
- Fire OS (kein Vega OS, siehe Haupt-README)
- Moonlight aus dem Amazon Appstore, einmal mit RetroHub gekoppelt

## Fertige APK

Jedes Release enthält `retrohub-tv.apk`. Der RetroHub-Server lädt sie beim Installieren mit und
liefert sie unter **`http://<container-ip>:8787/download/retrohub-tv.apk`** aus – diese Adresse tippst du in der
Downloader-App auf dem Fire TV ein. Direkt von GitHub:
`https://github.com/Acey-yo/RetroHub/releases/latest/download/retrohub-tv.apk`

## APK selbst bauen

**Ohne eigene Entwicklungsumgebung:** Repository auf GitHub hochladen – der Workflow
`.github/workflows/build.yml` baut die APK bei jedem Push. Danach unter *Actions* → Lauf →
*Artifacts* → `retrohub-tv-apk` herunterladen.

**Mit Android Studio:** Ordner `tvapp` öffnen, *Build → Build APK(s)*.

**Kommandozeile** (Android SDK installiert, `ANDROID_HOME` gesetzt):
```bash
cd tvapp && ./gradlew assembleRelease
# Ergebnis: app/build/outputs/apk/release/app-release.apk
```

Die Release-APK ist mit dem Debug-Schlüssel signiert – für eigene Geräte reicht das.

## Auf den Fire TV bringen

1. Fire TV: *Einstellungen → Mein Fire TV → Entwickleroptionen* → *ADB-Debugging* an und
   *Apps unbekannter Herkunft* für den Installationsweg erlauben (Entwickleroptionen erscheinen
   nach 7× Tippen auf *Info → Name des Geräts*).
2. Entweder per ADB vom PC: `adb connect <fire-tv-ip>` und `adb install app-release.apk`
3. oder mit der App *Downloader*: Adresse `<container-ip>:8787/download/retrohub-tv.apk` eingeben.

## Bedienung

- Beim ersten Start: Server-Adresse eingeben (z. B. `192.168.40.50` – Port 8787 ergänzt die App)
  oder *Im Netz suchen*.
- Fernbedienung: Steuerkreuz, OK = Spielen, Zurück, Menü-Taste = Menü.
- Controller am ESP32 steuern die Auswahl über den Server mit.
- Server-Adresse ändern: Menü → *Server-Adresse ändern*, oder bei „Server nicht erreichbar“ die
  Menü-Taste drücken.
