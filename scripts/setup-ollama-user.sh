#!/usr/bin/env bash
# Install and start the user Ollama unit bound to 127.0.0.1:11434.
# Does not pull models unless --pull is given. Does not need sudo.
set -euo pipefail
# shellcheck source=kontur-root.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kontur-root.sh"

PULL=0
for arg in "$@"; do
  case "$arg" in
    --pull) PULL=1 ;;
    -h|--help)
      cat <<'EOF'
Usage: setup-ollama-user.sh [--pull]

Install the user systemd unit for Ollama on 127.0.0.1:11434
with OLLAMA_NUM_PARALLEL=1. With --pull, download:
  qwen3:14b-q4_K_M
  bge-m3
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

OLLAMA_BIN=""
for candidate in "$HOME/.local/bin/ollama" /usr/local/bin/ollama /usr/bin/ollama; do
  if [[ -x "$candidate" ]]; then
    OLLAMA_BIN="$candidate"
    break
  fi
done
if [[ -z "$OLLAMA_BIN" ]]; then
  OLLAMA_BIN="$(command -v ollama || true)"
fi
if [[ -z "$OLLAMA_BIN" || ! -x "$OLLAMA_BIN" ]]; then
  echo "Ollama binary not found. Install Ollama first (see README.md)." >&2
  exit 1
fi

UNIT_SRC="$ROOT/deploy/ollama.service.in"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT_DST="$UNIT_DIR/ollama.service"
mkdir -p "$UNIT_DIR"
sed -e "s|@OLLAMA_BIN@|$OLLAMA_BIN|g" -e "s|@HOME@|$HOME|g" "$UNIT_SRC" > "$UNIT_DST"
chmod 644 "$UNIT_DST"

systemctl --user daemon-reload
systemctl --user enable --now ollama.service

if [[ "$PULL" -eq 1 ]]; then
  export OLLAMA_HOST=127.0.0.1:11434
  "$OLLAMA_BIN" pull qwen3:14b-q4_K_M
  "$OLLAMA_BIN" pull bge-m3
fi

systemctl --user --no-pager --full status ollama.service || true
echo "Ollama API: http://127.0.0.1:11434"
