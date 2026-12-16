#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"

for tpl in "$REPO_DIR"/systemd/*.service "$REPO_DIR"/systemd/*.timer; do
  name="$(basename "$tpl")"
  sed "s|__REPO_DIR__|$REPO_DIR|g" "$tpl" > "$UNIT_DIR/$name"
done

systemctl --user daemon-reload
echo "Installed systemd user units to $UNIT_DIR (pointing to $REPO_DIR)."
echo "Enable timers/services as needed, e.g.:"
echo "  systemctl --user enable --now routine-daily-digest.timer"
echo "  systemctl --user enable --now routine-autonomy.service"
