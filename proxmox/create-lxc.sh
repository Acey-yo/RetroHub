#!/usr/bin/env bash
# RetroHub – LXC-Container auf dem PROXMOX-HOST anlegen und einrichten.
#
# Direkt aus GitHub (in der Proxmox-Shell):
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/Acey-yo/RetroHub/main/proxmox/create-lxc.sh)"
#
# Aus einem ausgecheckten Repository:
#   bash proxmox/create-lxc.sh
#
# Ohne Rückfragen (alle Werte vorgeben, z. B. für Skripte):
#   NONINTERACTIVE=1 CTID=150 CORES=6 ROMS_HOST_PATH=/mnt/pve/nas/roms bash -c "$(curl -fsSL …)"
#
#   CTID            Container-ID (Standard: nächste freie)
#   CT_HOSTNAME     Hostname (retrohub)
#   STORAGE         Speicher für das Root-Dateisystem (erster passender)
#   TEMPLATE_STORE  Speicher für Vorlagen (erster passender)
#   BRIDGE          Netzwerk-Bridge (vmbr0)
#   IP / GW         statische Adresse "a.b.c.d/24" + Gateway, leer = DHCP
#   CORES / MEMORY  CPU-Kerne (6) / RAM in MB (4096)
#   DISK            Größe Root-Dateisystem in GB (24)
#   ROMS_HOST_PATH  Host-Ordner mit ROMs, wird nach /srv/retrohub/roms eingebunden (optional)
#   RENDER_NODE     GPU-Render-Node (/dev/dri/renderD128)
#   REPO / BRANCH   GitHub-Repository und Branch (Acey-yo/RetroHub, main)
set -euo pipefail

REPO="${REPO:-Acey-yo/RetroHub}"
BRANCH="${BRANCH:-main}"
RAW="https://raw.githubusercontent.com/$REPO/$BRANCH"

# Lokaler Modus, wenn das Skript aus einem ausgecheckten Repository läuft
SRC_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  _d="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  [ -f "$_d/server/install.sh" ] && SRC_DIR="$_d"
fi

c_ok=$'\033[1;32m'; c_hi=$'\033[1;35m'; c_err=$'\033[1;31m'; c_off=$'\033[0m'
log()  { printf '\n%s==> %s%s\n' "$c_hi" "$*" "$c_off"; }
die()  { printf '%sFehler: %s%s\n' "$c_err" "$*" "$c_off" >&2; exit 1; }

command -v pct >/dev/null || die "Dieses Skript läuft auf dem Proxmox-Host (pct fehlt)."
[ "$(id -u)" -eq 0 ] || die "Bitte als root ausführen."

RENDER_NODE="${RENDER_NODE:-/dev/dri/renderD128}"
[ -e "$RENDER_NODE" ] || die "$RENDER_NODE fehlt – ist die integrierte Grafik aktiv? (ls -l /dev/dri)"

# ---------------------------------------------------------------- Standardwerte
first_storage() { pvesm status -content "$1" 2>/dev/null | awk 'NR>1 && $3=="active" {print $1; exit}'; }
CTID="${CTID:-$(pvesh get /cluster/nextid)}"
CT_HOSTNAME="${CT_HOSTNAME:-retrohub}"
STORAGE="${STORAGE:-$(first_storage rootdir)}"
TEMPLATE_STORE="${TEMPLATE_STORE:-$(first_storage vztmpl)}"
BRIDGE="${BRIDGE:-vmbr0}"
CORES="${CORES:-6}"
MEMORY="${MEMORY:-4096}"
DISK="${DISK:-24}"
IP="${IP:-}"
GW="${GW:-}"
ROMS_HOST_PATH="${ROMS_HOST_PATH:-}"

# ---------------------------------------------------------------- Rückfragen
ask() {  # ask VAR "Frage" – übernimmt den aktuellen Wert als Vorschlag
  local var="$1" prompt="$2" cur="${!1}" ans
  if command -v whiptail >/dev/null; then
    ans=$(whiptail --title "RetroHub" --inputbox "$prompt" 10 72 "$cur" 3>&1 1>&2 2>&3) || die "Abgebrochen."
  else
    read -r -p "$prompt [$cur]: " ans </dev/tty || true
    ans="${ans:-$cur}"
  fi
  printf -v "$var" '%s' "$ans"
}

if [ "${NONINTERACTIVE:-0}" != "1" ] && [ -t 1 ] && [ -r /dev/tty ]; then
  if command -v whiptail >/dev/null; then
    whiptail --title "RetroHub" --yesno "RetroHub als neuen LXC-Container installieren?\n\nRetro-Spiele vom Proxmox-Server auf den Fernseher streamen (Sunshine + RetroArch + eigene Oberfläche).\n\nDer Container wird privilegiert angelegt (nötig für virtuelle Gamepads)." 14 72 || die "Abgebrochen."
  fi
  ask CTID "Container-ID"
  ask CT_HOSTNAME "Hostname (Moonlight zeigt den Server als „RetroHub“)"
  ask STORAGE "Speicher für den Container ($(pvesm status -content rootdir | awk 'NR>1{printf "%s ", $1}'))"
  ask CORES "CPU-Kerne (der t740 hat 8 Threads)"
  ask MEMORY "Arbeitsspeicher in MB"
  ask DISK "Festplatte in GB"
  ask BRIDGE "Netzwerk-Bridge"
  ask IP "IP-Adresse mit Präfix, z. B. 192.168.40.50/24 (leer = DHCP)"
  [ -n "$IP" ] && ask GW "Gateway, z. B. 192.168.40.1"
  ask ROMS_HOST_PATH "Host-Ordner mit ROMs einbinden, z. B. /mnt/pve/nas/roms (leer = ROMs im Container)"
fi

[ -n "$STORAGE" ] || die "Kein Speicher für Container gefunden (STORAGE setzen)."
[ -n "$TEMPLATE_STORE" ] || die "Kein Speicher für Vorlagen gefunden (TEMPLATE_STORE setzen)."
pct status "$CTID" >/dev/null 2>&1 && die "Container $CTID existiert bereits."
if [ -n "$ROMS_HOST_PATH" ] && [ ! -d "$ROMS_HOST_PATH" ]; then die "ROM-Ordner $ROMS_HOST_PATH existiert nicht."; fi

# ---------------------------------------------------------------- Host vorbereiten
log "Host vorbereiten (uinput, udev-Regeln)"
modprobe uinput
grep -qx uinput /etc/modules-load.d/retrohub.conf 2>/dev/null || echo uinput > /etc/modules-load.d/retrohub.conf
if [ -n "$SRC_DIR" ]; then
  install -m 644 "$SRC_DIR/server/deploy/udev/99-retrohub.rules" /etc/udev/rules.d/99-retrohub.rules
else
  curl -fsSL "$RAW/server/deploy/udev/99-retrohub.rules" -o /etc/udev/rules.d/99-retrohub.rules \
    || die "udev-Regel konnte nicht von GitHub geladen werden ($RAW)."
fi
udevadm control --reload-rules
udevadm trigger --subsystem-match=misc --subsystem-match=drm --subsystem-match=input

# ---------------------------------------------------------------- Vorlage
log "Debian-13-Vorlage suchen"
pveam update >/dev/null || true
TEMPLATE=$(pveam available --section system | awk '{print $2}' | grep -E '^debian-13-standard_.*amd64' | sort -V | tail -n1)
[ -n "$TEMPLATE" ] || die "Keine Debian-13-Vorlage gefunden (pveam available --section system)."
pveam list "$TEMPLATE_STORE" | grep -q "$TEMPLATE" || pveam download "$TEMPLATE_STORE" "$TEMPLATE"

# ---------------------------------------------------------------- Container
log "Container $CTID ($CT_HOSTNAME) anlegen"
if [ -n "$IP" ]; then NET="name=eth0,bridge=$BRIDGE,ip=$IP${GW:+,gw=$GW}"; else NET="name=eth0,bridge=$BRIDGE,ip=dhcp"; fi
ROOT_PW="$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 16)"

pct create "$CTID" "$TEMPLATE_STORE:vztmpl/$TEMPLATE" \
  --hostname "$CT_HOSTNAME" --ostype debian --unprivileged 0 --features nesting=1 \
  --cores "$CORES" --memory "$MEMORY" --swap 1024 \
  --rootfs "$STORAGE:$DISK" --net0 "$NET" --onboot 1 --tags retrohub \
  --password "$ROOT_PW" --description "RetroHub – Retro-Spiele-Streaming (https://github.com/$REPO)"

cat >> "/etc/pve/lxc/$CTID.conf" <<EOF
lxc.cgroup2.devices.allow: c 226:* rwm
lxc.cgroup2.devices.allow: c 13:* rwm
lxc.cgroup2.devices.allow: c 10:223 rwm
lxc.mount.entry: /dev/dri dev/dri none bind,optional,create=dir
lxc.mount.entry: /dev/input dev/input none bind,optional,create=dir
lxc.mount.entry: /dev/uinput dev/uinput none bind,optional,create=file
lxc.mount.entry: /run/udev mnt/host-udev none bind,ro,optional,create=dir
EOF

[ -n "$ROMS_HOST_PATH" ] && pct set "$CTID" -mp0 "$ROMS_HOST_PATH,mp=/srv/retrohub/roms"

log "Container starten"
pct start "$CTID"
for _ in $(seq 1 60); do
  pct exec "$CTID" -- sh -c 'getent hosts deb.debian.org >/dev/null 2>&1' && break
  sleep 2
done

# ---------------------------------------------------------------- RetroHub holen
if [ -n "$SRC_DIR" ]; then
  log "RetroHub aus $SRC_DIR in den Container kopieren"
  TMP_TAR="$(mktemp /tmp/retrohub.XXXXXX.tar.gz)"
  tar -C "$SRC_DIR" --exclude='./tvapp' --exclude='./firmware/build' --exclude='./.git' -czf "$TMP_TAR" .
  pct push "$CTID" "$TMP_TAR" /root/retrohub.tar.gz
  rm -f "$TMP_TAR"
  pct exec "$CTID" -- sh -c 'mkdir -p /opt/retrohub && tar -C /opt/retrohub -xzf /root/retrohub.tar.gz && rm /root/retrohub.tar.gz'
else
  log "RetroHub von GitHub holen ($REPO, $BRANCH)"
  pct exec "$CTID" -- bash -c "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq git ca-certificates >/dev/null && git clone --depth 1 --branch '$BRANCH' 'https://github.com/$REPO.git' /opt/retrohub"
fi

log "Installer im Container ausführen (dauert einige Minuten)"
pct exec "$CTID" -- env RETROHUB_REPO="$REPO" bash /opt/retrohub/server/install.sh

CT_IP=$(pct exec "$CTID" -- hostname -I | awk '{print $1}')
cat <<EOF

${c_ok}Fertig – RetroHub läuft in Container $CTID unter $CT_IP.${c_off}

  Einstellungen:  http://$CT_IP:8787/admin/
  Fire-TV-App:    in der Downloader-App   $CT_IP/app.apk   eingeben  (sonst $CT_IP:8787/app.apk)

  Root-Passwort des Containers: $ROOT_PW
  (notieren oder ändern:  pct exec $CTID -- passwd)

  Aktualisieren:  pct exec $CTID -- retrohub-update
EOF
