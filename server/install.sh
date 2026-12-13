#!/usr/bin/env bash
# RetroHub – Installation IM Container (Debian 13 "trixie").
# Wird normalerweise von proxmox/create-lxc.sh aufgerufen, kann aber auch erneut
# ausgeführt werden (Update): bash /opt/retrohub/server/install.sh
#
# Optionen (Umgebungsvariablen):
#   SKIP_ASSETS=1       RetroArch-Menügrafik/Shader nicht laden
#   SUNSHINE_DEB_URL=…  bestimmtes Sunshine-Paket verwenden
#   CORES="mesen snes9x …"  nur diese Cores laden
set -euo pipefail

APP=/opt/retrohub
DATA=/var/lib/retrohub
SRV=/srv/retrohub
USER_NAME=retrohub
USER_ID=1000
ENV_FILE=/etc/retrohub/retrohub.env
BUILDBOT=https://buildbot.libretro.com
# GitHub-Repository für Updates und Downloads (App, Firmware)
if [ -z "${RETROHUB_REPO:-}" ]; then
  RETROHUB_REPO=$(git -C "$APP" config --get remote.origin.url 2>/dev/null | sed -E 's#^.*github\.com[:/]##; s#\.git$##' || true)
fi
RETROHUB_REPO="${RETROHUB_REPO:-Acey-yo/RetroHub}"

log()  { printf '\n\033[1;35m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWarnung: %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31mFehler: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Bitte als root ausführen."
[ -d "$APP/server/retrohub" ] || die "RetroHub-Dateien fehlen unter $APP"
. /etc/os-release
[ "${VERSION_CODENAME:-}" = "trixie" ] || warn "Getestet für Debian 13 (trixie), gefunden: ${PRETTY_NAME:-?}"

export DEBIAN_FRONTEND=noninteractive

# ---------------------------------------------------------------- Update-Befehl
# Ganz am Anfang, damit er auch nach einem abgebrochenen Lauf vorhanden ist
cat > /usr/local/bin/retrohub-update <<'UPD'
#!/usr/bin/env bash
# RetroHub aktualisieren: neuesten Stand von GitHub holen und Installer erneut ausführen
set -euo pipefail
cd /opt/retrohub
if [ -d .git ]; then
  branch=$(git rev-parse --abbrev-ref HEAD)
  git fetch --depth 1 origin "$branch"
  git reset --hard "origin/$branch"
else
  echo "Kein Git-Checkout unter /opt/retrohub – nur der Installer läuft erneut." >&2
fi
exec bash /opt/retrohub/server/install.sh
UPD
chmod 755 /usr/local/bin/retrohub-update
# auch unter /usr/bin, falls /usr/local/bin bei "pct exec" nicht im Suchpfad liegt
ln -sf /usr/local/bin/retrohub-update /usr/bin/retrohub-update

# ---------------------------------------------------------------- Pakete
log "Pakete installieren"
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates curl git jq unzip dbus-user-session samba \
  sway swaybg pipewire pipewire-pulse wireplumber \
  mesa-va-drivers mesa-vulkan-drivers libvulkan1 vainfo libgl1-mesa-dri \
  retroarch chromium fonts-dejavu-core \
  python3 python3-venv python3-evdev \
  || die "Paketinstallation fehlgeschlagen"
# optional (Core-Infos; sonst lädt der Installer sie vom libretro-Buildbot)
apt-get install -y --no-install-recommends libretro-core-info >/dev/null 2>&1 || true
# optional: ADB zum Wecken des Fire TV, wenn ein Controller eingeschaltet wird
apt-get install -y --no-install-recommends adb >/dev/null 2>&1 || warn "adb nicht installiert – Fire TV wecken geht dann nicht"

# Der Container nutzt die udev-Datenbank des Hosts (eingeblendet) – eigener udevd stört nur
systemctl mask systemd-udevd.service systemd-udevd-control.socket systemd-udevd-kernel.socket >/dev/null 2>&1 || true

# ---------------------------------------------------------------- Benutzer
log "Benutzer $USER_NAME einrichten"
if ! id "$USER_NAME" >/dev/null 2>&1; then
  useradd -m -u "$USER_ID" -s /bin/bash "$USER_NAME"
fi
for g in video render input audio systemd-journal; do
  getent group "$g" >/dev/null && usermod -aG "$g" "$USER_NAME"
done
loginctl enable-linger "$USER_NAME"

# ---------------------------------------------------------------- Verzeichnisse
log "Verzeichnisse anlegen"
install -d -o "$USER_NAME" -g "$USER_NAME" "$DATA" "$DATA/cores" "$DATA/retroarch" "$DATA/logs" "$DATA/download" \
  "$SRV" "$SRV/bios" "$SRV/saves" "$SRV/media" "$SRV/gamelists"
install -d "$SRV/roms"
# ROM-Ordner nur anlegen, wenn er nicht vom Host eingebunden ist
if ! mountpoint -q "$SRV/roms"; then
  chown "$USER_NAME:$USER_NAME" "$SRV/roms"
  for d in nes snes n64 gb gbc gba nds psx psp mastersystem megadrive gamegear dreamcast pcengine atari2600 arcade; do
    install -d -o "$USER_NAME" -g "$USER_NAME" "$SRV/roms/$d"
  done
fi
[ -f "$DATA/sway-output.conf" ] || echo "output * mode 1920x1080@60Hz" > "$DATA/sway-output.conf"
chown "$USER_NAME:$USER_NAME" "$DATA/sway-output.conf"

# ---------------------------------------------------------------- Python
log "RetroHub-Dienst (Python) einrichten"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install --quiet --upgrade pip
"$APP/venv/bin/pip" install --quiet -r "$APP/server/requirements.txt"
chmod +x "$APP/server/bin/retrohub-session" "$APP/server/inputd/retrohub_inputd.py"

# ---------------------------------------------------------------- Sunshine
log "Sunshine installieren"
if ! command -v sunshine >/dev/null 2>&1; then
  url="${SUNSHINE_DEB_URL:-}"
  if [ -z "$url" ]; then
    url=$(curl -fsSL https://api.github.com/repos/LizardByte/Sunshine/releases/latest \
      | jq -r '.assets[].browser_download_url' \
      | grep -Ei '(debian[-_.]?trixie|debian[-_.]?13).*amd64\.deb$' | head -n1 || true)
  fi
  [ -n "$url" ] || die "Kein Sunshine-Paket für Debian 13 gefunden. Setze SUNSHINE_DEB_URL=… (Releases: https://github.com/LizardByte/Sunshine/releases)"
  curl -fL --retry 3 -o /tmp/sunshine.deb "$url"
  apt-get install -y /tmp/sunshine.deb
  rm -f /tmp/sunshine.deb
fi

# ---------------------------------------------------------------- Zugangsdaten
install -d -m 750 -o root -g "$USER_NAME" /etc/retrohub
if [ ! -f "$ENV_FILE" ]; then
  SUN_PW=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)
  cat > "$ENV_FILE" <<EOF
# RetroHub – wird vom Installer erzeugt
SUNSHINE_USER=admin
SUNSHINE_PASSWORD=$SUN_PW
# Früher: Token für die Einstellungen. Jetzt gibt es ein Passwort (beim ersten Öffnen festlegen,
# vergessen: retrohub-passwd). Ein hier eingetragenes Token wird nur noch dafür einmal gebraucht.
RETROHUB_ADMIN_TOKEN=
# Anzahl virtueller Gamepads und UDP-Port für die ESP32-Empfänger
RETROHUB_PADS=4
RETROHUB_UDP_PORT=48200
EOF
  chown root:"$USER_NAME" "$ENV_FILE"
  chmod 640 "$ENV_FILE"
  runuser -u "$USER_NAME" -- env HOME=/home/$USER_NAME sunshine --creds admin "$SUN_PW" >/dev/null 2>&1 \
    || warn "Sunshine-Zugangsdaten konnten nicht gesetzt werden – im Sunshine-Web-UI (Port 47990) selbst anlegen und unter RetroHub > Stream eintragen."
fi
grep -q '^RETROHUB_REPO=' "$ENV_FILE" || echo "RETROHUB_REPO=$RETROHUB_REPO" >> "$ENV_FILE"
if ! grep -q '^RETROHUB_SMB_PASSWORD=' "$ENV_FILE"; then
  echo "# Netzwerkordner \\\\<ip>\\retrohub (Benutzer retrohub)" >> "$ENV_FILE"
  echo "RETROHUB_SMB_PASSWORD=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 12)" >> "$ENV_FILE"
fi
# shellcheck disable=SC1090
. "$ENV_FILE"

# ---------------------------------------------------------------- Netzwerkordner (SMB)
log "Netzwerkordner für ROMs einrichten"
cat > /etc/samba/smb.conf <<'SMB'
# RetroHub – wird vom Installer geschrieben
[global]
   workgroup = WORKGROUP
   server string = RetroHub
   server role = standalone server
   map to guest = never
   server min protocol = SMB2
   disable netbios = yes
   smb ports = 445
   load printers = no
   printing = bsd
   printcap name = /dev/null
   disable spoolss = yes
   log file = /var/log/samba/log.%m
   max log size = 1000

[retrohub]
   comment = RetroHub: roms, bios, media, gamelists, saves
   path = /srv/retrohub
   valid users = retrohub
   read only = no
   force user = retrohub
   force group = retrohub
   create mask = 0664
   directory mask = 0775
SMB
(printf '%s\n%s\n' "$RETROHUB_SMB_PASSWORD" "$RETROHUB_SMB_PASSWORD") | smbpasswd -s -a "$USER_NAME" >/dev/null
systemctl disable --now nmbd.service >/dev/null 2>&1 || true
systemctl enable smbd.service >/dev/null 2>&1 || true
systemctl restart smbd.service || warn "Samba (smbd) startet nicht – Netzwerkordner nicht verfügbar"

# ---------------------------------------------------------------- RetroArch-Cores & Dateien
log "RetroArch-Cores laden"
if [ -z "${CORES:-}" ]; then
  CORES=$(cd "$APP/server" && "$APP/venv/bin/python" -c 'from retrohub.systems import all_core_ids; print(" ".join(all_core_ids()))')
fi
for core in $CORES; do
  f="$DATA/cores/${core}_libretro.so"
  if [ -f "$f" ]; then continue; fi
  if curl -fsSL --retry 2 -o /tmp/core.zip "$BUILDBOT/nightly/linux/x86_64/latest/${core}_libretro.so.zip"; then
    unzip -o -q /tmp/core.zip -d "$DATA/cores/" && echo "  ✓ $core"
  else
    warn "Core $core nicht verfügbar"
  fi
done
rm -f /tmp/core.zip

if [ ! -d /usr/share/libretro/info ] && [ ! -d "$DATA/retroarch/info" ]; then
  mkdir -p "$DATA/retroarch"
  curl -fsSL -o /tmp/info.zip "$BUILDBOT/assets/frontend/info.zip" && unzip -o -q /tmp/info.zip -d "$DATA/retroarch/info" || warn "Core-Infos nicht geladen"
fi
if [ "${SKIP_ASSETS:-0}" != "1" ]; then
  if [ ! -d "$DATA/retroarch/assets/ozone" ]; then
    log "RetroArch-Menügrafik laden (einmalig, ca. 100 MB)"
    mkdir -p "$DATA/retroarch"
    curl -fsSL -o /tmp/assets.zip "$BUILDBOT/assets/frontend/assets.zip" \
      && unzip -o -q /tmp/assets.zip -d "$DATA/retroarch/assets" || warn "Menügrafik nicht geladen (RetroArch nutzt dann das schlichte Menü)"
  fi
  if [ ! -d "$DATA/retroarch/shaders/shaders_slang" ]; then
    log "Bildfilter (Shader) laden"
    mkdir -p "$DATA/retroarch/shaders"
    curl -fsSL -o /tmp/shaders.zip "$BUILDBOT/assets/frontend/shaders_slang.zip" \
      && unzip -o -q /tmp/shaders.zip -d "$DATA/retroarch/shaders/shaders_slang" || warn "Shader nicht geladen"
  fi
  rm -f /tmp/assets.zip /tmp/shaders.zip /tmp/info.zip
fi
# ---------------------------------------------------------------- Downloads (Fire-TV-App, ESP32-Firmware)
log "Fire-TV-App und ESP32-Firmware aus dem neuesten Release laden"
for f in retrohub-tv.apk retrohub-esp32-olimex-poe.bin retrohub-esp32-wt32-eth01.bin retrohub-esp32-wifi.bin \
         retrohub-esp32-olimex-poe-app.bin retrohub-esp32-wt32-eth01-app.bin retrohub-esp32-wifi-app.bin; do
  if curl -fsSL --retry 2 -o "$DATA/download/$f.tmp" "https://github.com/$RETROHUB_REPO/releases/latest/download/$f"; then
    mv "$DATA/download/$f.tmp" "$DATA/download/$f" && echo "  ✓ $f"
  else
    rm -f "$DATA/download/$f.tmp"
    if [ -f "$APP/firmware/prebuilt/$f" ]; then
      cp "$APP/firmware/prebuilt/$f" "$DATA/download/$f" && echo "  ✓ $f (aus dem Repository)"
    else
      warn "$f noch nicht verfügbar – später mit retrohub-update erneut versuchen"
    fi
  fi
done
chown -R "$USER_NAME:$USER_NAME" "$DATA"


# ---------------------------------------------------------------- Dienste
log "Dienste einrichten"
install -m 644 "$APP/server/deploy/systemd/system/"*.service /etc/systemd/system/
install -m 644 "$APP/server/deploy/systemd/user/"*.service /etc/systemd/user/
systemctl daemon-reload
systemctl enable --now retrohub-udev-bridge.service || warn "udev-Brücke nicht aktiv (Host-Mount /mnt/host-udev fehlt?)"
systemctl enable retrohub-inputd.service
# bei Updates neu starten, sonst läuft der alte Input-Daemon weiter
systemctl restart retrohub-inputd.service

systemctl start "user@$USER_ID.service"
for i in $(seq 1 20); do [ -S "/run/user/$USER_ID/bus" ] && break; sleep 0.5; done
as_user() { runuser -u "$USER_NAME" -- env XDG_RUNTIME_DIR="/run/user/$USER_ID" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$USER_ID/bus" "$@"; }
as_user systemctl --user daemon-reload
# Sunshine bringt eventuell einen eigenen Benutzerdienst mit – den nutzen wir nicht
as_user systemctl --user disable --now app-dev.lizardbyte.app.Sunshine.service sunshine.service >/dev/null 2>&1 || true
as_user systemctl --user enable --now pipewire.socket pipewire-pulse.socket wireplumber.service >/dev/null 2>&1 || true
as_user systemctl --user enable retrohub-sway.service retrohub-sunshine.service retrohub.service
as_user systemctl --user restart retrohub-sway.service
sleep 2
as_user systemctl --user restart retrohub-sunshine.service retrohub.service

# ---------------------------------------------------------------- Kurze Adresse und Passwort
# Port 80 darf RetroHub selbst öffnen (leitet auf 8787 um): Fire-TV-App unter <ip>/app.apk
echo "net.ipv4.ip_unprivileged_port_start=80" > /etc/sysctl.d/90-retrohub.conf
SHORT_OK=1
sysctl -q -w net.ipv4.ip_unprivileged_port_start=80 >/dev/null 2>&1 || SHORT_OK=0

# Passwort der Weboberfläche vergessen? -> retrohub-passwd (oder retrohub-passwd --clear)
cat > /usr/local/bin/retrohub-passwd <<PWD
#!/bin/sh
# Passwort für die RetroHub-Einstellungen setzen oder mit --clear löschen
cd $APP/server && exec runuser -u $USER_NAME -- env RETROHUB_DATA=$DATA $APP/venv/bin/python -m retrohub.auth "\$@"
PWD
chmod 755 /usr/local/bin/retrohub-passwd
ln -sf /usr/local/bin/retrohub-passwd /usr/bin/retrohub-passwd

# ---------------------------------------------------------------- Fertig
IP=$(hostname -I | awk '{print $1}')
if [ "$SHORT_OK" = 1 ]; then APP_URL="$IP/app.apk"; else APP_URL="$IP:8787/app.apk"; fi
cat <<EOF

$(printf '\033[1;32m')RetroHub ist installiert.$(printf '\033[0m')

  Einstellungen:   http://$IP:8787/admin/
  Passwort:        beim ersten Öffnen festlegen (vergessen: retrohub-passwd)
  Couch-Ansicht:   http://$IP:8787/couch/
  Fire-TV-App:     in der Downloader-App  $APP_URL  eingeben
  ESP32 flashen:   https://${RETROHUB_REPO%%/*}.github.io/${RETROHUB_REPO#*/}/  (Chrome/Edge am PC)
  Sunshine-Web-UI: https://$IP:47990  (Benutzer admin / Passwort in $ENV_FILE)

  Netzwerkordner:  \\\\$IP\\retrohub   (Benutzer retrohub, Passwort $RETROHUB_SMB_PASSWORD)
                   darin roms\\<konsole>\\ (z. B. n64, snes, psx) und bios\\

Nächste Schritte:
  1. ROMs in den Netzwerkordner kopieren, dann „Bibliothek > Jetzt scannen“.
  2. RetroHub-App auf dem Fire TV: Downloader-App, Adresse $APP_URL
     (Moonlight ist eingebaut, die App koppelt sich selbst).
  Später aktualisieren:  retrohub-update
EOF
