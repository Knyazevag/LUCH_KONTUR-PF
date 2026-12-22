#!/usr/bin/env bash
# Start the local KONTUR text-assistant UI on 127.0.0.1:8000.
set -euo pipefail
# shellcheck source=kontur-root.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kontur-root.sh"
APP="$ROOT/app"
VENV_PY="$APP/.venv/bin/python"
UVICORN="$APP/.venv/bin/uvicorn"

if [[ ! -x "$UVICORN" || ! -x "$VENV_PY" ]]; then
  echo "KONTUR assistant venv is missing: $APP/.venv" >&2
  exit 1
fi

export PYTHONPATH="$APP"
export PATH="/usr/bin:/bin:$APP/.venv/bin"
export KONTUR_ROOT="$ROOT"
cd "$APP"
exec "$UVICORN" main:app --host 127.0.0.1 --port 8000
