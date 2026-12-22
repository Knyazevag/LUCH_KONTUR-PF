#!/usr/bin/env bash
# Resolve the KONTUR install root. Sourced by helper scripts.
# Priority: KONTUR_ROOT, then the parent of this scripts/ directory.

if [[ -n "${KONTUR_ROOT:-}" ]]; then
  ROOT="$(cd "$KONTUR_ROOT" && pwd)"
else
  _KONTUR_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  ROOT="$(cd "$_KONTUR_SCRIPTS/.." && pwd)"
fi
export KONTUR_ROOT="$ROOT"
