#!/usr/bin/env bash
# Wait until the local KONTUR-PF assistant answers, then open the default browser.
set -euo pipefail
URL="http://127.0.0.1:8000/"

for _ in $(seq 1 90); do
  if curl -sf -o /dev/null --max-time 2 "$URL"; then
    exec xdg-open "$URL"
  fi
  sleep 1
done

echo "KONTUR-PF did not become ready at $URL" >&2
exit 1
