#!/usr/bin/env bash
# RetroHub im bestehenden Container aktualisieren (auf dem Proxmox-Host):
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/Acey-yo/retrohub/main/proxmox/update-lxc.sh)" -- <CTID>
# oder im Container selbst:  retrohub-update
set -euo pipefail
REPO="${REPO:-Acey-yo/retrohub}"
BRANCH="${BRANCH:-main}"
CTID="${1:-}"
if [ -z "$CTID" ]; then
  CTID=$(pct list | awk 'NR>1 && $3=="retrohub" {print $1; exit}')
  [ -n "$CTID" ] || { echo "Container-ID angeben:  … -- <CTID>" >&2; exit 1; }
fi
# udev-Regel auf dem Host auffrischen
curl -fsSL "https://raw.githubusercontent.com/$REPO/$BRANCH/server/deploy/udev/99-retrohub.rules" \
  -o /etc/udev/rules.d/99-retrohub.rules && udevadm control --reload-rules
pct exec "$CTID" -- retrohub-update
