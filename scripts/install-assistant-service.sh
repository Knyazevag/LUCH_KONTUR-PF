#!/usr/bin/env bash
# Install and start the user systemd unit for the KONTUR assistant UI.
# Does not need sudo. Substitutes the install root into the unit template.
set -euo pipefail
# shellcheck source=kontur-root.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kontur-root.sh"
UNIT_SRC="$ROOT/deploy/kontur-assistant.service.in"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT_DST="$UNIT_DIR/kontur-assistant.service"

if [[ ! -f "$UNIT_SRC" ]]; then
  echo "Unit template missing: $UNIT_SRC" >&2
  exit 1
fi

mkdir -p "$UNIT_DIR"
sed "s|@KONTUR_ROOT@|$ROOT|g" "$UNIT_SRC" > "$UNIT_DST"
chmod 644 "$UNIT_DST"
chmod +x "$ROOT/scripts/run-assistant-ui.sh" "$ROOT/scripts/install-assistant-service.sh"

systemctl --user daemon-reload
# Old desk UI must not take port 8000 or become the main page again.
systemctl --user disable --now kontur-ui.service >/dev/null 2>&1 || true
systemctl --user enable --now kontur-assistant.service
systemctl --user --no-pager --full status kontur-assistant.service || true
