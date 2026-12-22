#!/usr/bin/env bash
# Install the GNOME autostart entry that opens KONTUR-PF after login.
# Does not need sudo. Helper scripts stay under the install root.
set -euo pipefail
# shellcheck source=kontur-root.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kontur-root.sh"
SRC="$ROOT/deploy/kontur-assistant-autostart.desktop.in"
DST_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DST="$DST_DIR/kontur-assistant.desktop"

if [[ ! -f "$SRC" ]]; then
  echo "Autostart template missing: $SRC" >&2
  exit 1
fi

chmod +x "$ROOT/scripts/open-assistant-ui.sh" "$ROOT/scripts/install-assistant-autostart.sh"
mkdir -p "$DST_DIR"
sed "s|@KONTUR_ROOT@|$ROOT|g" "$SRC" > "$DST"
chmod 644 "$DST"
echo "Autostart installed: $DST"
