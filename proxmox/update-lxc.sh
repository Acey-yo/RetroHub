#!/usr/bin/env bash
# RetroHub im bestehenden Container aktualisieren (auf dem Proxmox-Host):
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/Acey-yo/RetroHub/main/proxmox/update-lxc.sh)" -- <CTID>
# Ohne ID wird der Container mit dem Namen "retrohub" genommen.
# Funktioniert auch bei älteren Installationen ohne Git-Checkout oder ohne retrohub-update.
set -euo pipefail
REPO="${REPO:-Acey-yo/RetroHub}"
BRANCH="${BRANCH:-main}"
CTID="${1:-}"
if [ -z "$CTID" ]; then
  CTID=$(pct list | awk 'NR>1 && $NF=="retrohub" {print $1; exit}')
  [ -n "$CTID" ] || { echo "Container-ID angeben:  … -- <CTID>" >&2; exit 1; }
fi
echo "==> Aktualisiere RetroHub in Container $CTID"

# udev-Regel auf dem Host auffrischen
curl -fsSL "https://raw.githubusercontent.com/$REPO/$BRANCH/server/deploy/udev/99-retrohub.rules" \
  -o /etc/udev/rules.d/99-retrohub.rules && udevadm control --reload-rules

pct exec "$CTID" -- bash -c "
set -e
export DEBIAN_FRONTEND=noninteractive
command -v git >/dev/null || { apt-get update -qq; apt-get install -y -qq git ca-certificates >/dev/null; }
if [ -d /opt/retrohub/.git ]; then
  cd /opt/retrohub
  git fetch --depth 1 origin '$BRANCH'
  git reset --hard 'origin/$BRANCH'
else
  echo 'Kein Git-Checkout – lade RetroHub neu von GitHub'
  rm -rf /opt/retrohub.new
  git clone --depth 1 --branch '$BRANCH' 'https://github.com/$REPO.git' /opt/retrohub.new
  [ -d /opt/retrohub/venv ] && mv /opt/retrohub/venv /opt/retrohub.new/venv
  rm -rf /opt/retrohub
  mv /opt/retrohub.new /opt/retrohub
fi
RETROHUB_REPO='$REPO' bash /opt/retrohub/server/install.sh
"
echo
echo "==> RetroHub $(pct exec "$CTID" -- cat /opt/retrohub/VERSION) ist installiert."
echo "    Nächstes Mal reicht:  pct exec $CTID -- retrohub-update"
