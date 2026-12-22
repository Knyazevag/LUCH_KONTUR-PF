#!/usr/bin/env bash
# Install KONTUR-PF into an install root (default: $HOME/KONTUR).
# Does not start a second copy when --dry-run or --help is used.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${KONTUR_ROOT:-$HOME/KONTUR}"
DRY_RUN=0
SKIP_APT=0
SKIP_OLLAMA=0
PULL_MODELS=0
FORCE=0
ENABLE_LINGER=1

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Install the KONTUR-PF assistant.

Options:
  --prefix DIR     Install root (default: $HOME/KONTUR, or $KONTUR_ROOT)
  --dry-run        Print planned actions and exit; change nothing
  --skip-apt       Do not install Ubuntu packages
  --skip-ollama    Do not install or start the user Ollama unit
  --pull-models    Pull qwen3:14b-q4_K_M and bge-m3 after Ollama is up
  --no-linger      Do not enable systemd user linger
  --force          Allow install even if the destination already has KONTUR
  -h, --help       Show this help

The assistant listens on http://127.0.0.1:8000/
Ollama listens on 127.0.0.1:11434
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      PREFIX="${2:-}"
      if [[ -z "$PREFIX" ]]; then
        echo "--prefix needs a directory" >&2
        exit 2
      fi
      shift 2
      ;;
    --dry-run) DRY_RUN=1; shift ;;
    --skip-apt) SKIP_APT=1; shift ;;
    --skip-ollama) SKIP_OLLAMA=1; shift ;;
    --pull-models) PULL_MODELS=1; shift ;;
    --no-linger) ENABLE_LINGER=0; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

PREFIX="${PREFIX/#\~/$HOME}"
if [[ "$PREFIX" != /* ]]; then
  PREFIX="$(pwd)/$PREFIX"
fi

say() { printf '%s\n' "$*"; }

planned() {
  say "Install root:     $PREFIX"
  say "Source repo:      $REPO_DIR"
  say "Python venv:      $PREFIX/app/.venv"
  say "UI:               http://127.0.0.1:8000/"
  say "Ollama:           127.0.0.1:11434"
  say "Chat model:       qwen3:14b-q4_K_M (GPU)"
  say "Embed model:      bge-m3 (CPU)"
  say "apt packages:     $([[ $SKIP_APT -eq 1 ]] && echo skip || echo install from packages-apt.txt)"
  say "Ollama unit:      $([[ $SKIP_OLLAMA -eq 1 ]] && echo skip || echo user systemd)"
  say "Pull models:      $([[ $PULL_MODELS -eq 1 ]] && echo yes || echo no)"
  say "User linger:      $([[ $ENABLE_LINGER -eq 1 ]] && echo enable || echo skip)"
}

if [[ "$DRY_RUN" -eq 1 ]]; then
  say "Dry run: no files, packages, or services will be changed."
  planned
  exit 0
fi

if [[ "$FORCE" -ne 1 && -x "$PREFIX/app/.venv/bin/uvicorn" && -f "$PREFIX/app/main.py" ]]; then
  echo "Destination already looks like a KONTUR install: $PREFIX" >&2
  echo "Re-run with --force to update it, or choose another --prefix." >&2
  exit 1
fi

planned

mkdir -p "$PREFIX"
PREFIX="$(cd "$PREFIX" && pwd)"

if [[ "$SKIP_APT" -ne 1 ]]; then
  mapfile -t APT_PKGS < <(grep -v '^#' "$REPO_DIR/packages-apt.txt" | grep -v '^$')
  if [[ "${#APT_PKGS[@]}" -gt 0 ]]; then
    sudo apt-get update
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${APT_PKGS[@]}"
  fi
fi

mkdir -p "$PREFIX/app" "$PREFIX/scripts" "$PREFIX/deploy" "$PREFIX/docs" \
  "$PREFIX/archive" "$PREFIX/index/ocr_cache" "$PREFIX/exports" "$PREFIX/logs"

copy_tree() {
  local src="$1"
  local dst="$2"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete --exclude '.venv/' --exclude '__pycache__/' "$src/" "$dst/"
  else
    rm -rf "$dst"
    mkdir -p "$dst"
    cp -a "$src/." "$dst/"
    rm -rf "$dst/.venv" "$dst/__pycache__"
  fi
}

if [[ "$REPO_DIR" != "$PREFIX" ]]; then
  copy_tree "$REPO_DIR/app" "$PREFIX/app"
  copy_tree "$REPO_DIR/scripts" "$PREFIX/scripts"
  copy_tree "$REPO_DIR/deploy" "$PREFIX/deploy"
  copy_tree "$REPO_DIR/docs" "$PREFIX/docs"
  cp -a "$REPO_DIR/requirements.txt" "$PREFIX/requirements.txt"
  cp -a "$REPO_DIR/packages-apt.txt" "$PREFIX/packages-apt.txt"
  mkdir -p "$PREFIX/deploy"
  cp -a "$REPO_DIR/deploy/torch-cpu-constraints.txt" "$PREFIX/deploy/torch-cpu-constraints.txt"
  cp -a "$REPO_DIR/README.md" "$PREFIX/README.md"
  cp -a "$REPO_DIR/install.sh" "$PREFIX/install.sh"
fi

chmod +x "$PREFIX/install.sh" "$PREFIX/scripts/"*.sh
touch "$PREFIX/archive/.gitkeep" "$PREFIX/index/.gitkeep" \
  "$PREFIX/index/ocr_cache/.gitkeep" "$PREFIX/exports/.gitkeep" "$PREFIX/logs/.gitkeep"

if ! python3 -m venv "$PREFIX/app/.venv"; then
  echo "python3 -m venv failed. Install python3-venv (see packages-apt.txt) and rerun." >&2
  exit 1
fi
VENV_PY="$PREFIX/app/.venv/bin/python"
if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
  "$VENV_PY" -m ensurepip --upgrade
fi
"$VENV_PY" -m pip install --upgrade pip
# CPU torch is enough for Docling tables and avoids the multi-gigabyte CUDA wheels.
"$VENV_PY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
CONSTRAINTS="$PREFIX/deploy/torch-cpu-constraints.txt"
"$VENV_PY" -m pip install -r "$PREFIX/requirements.txt" -c "$CONSTRAINTS" \
  --extra-index-url https://download.pytorch.org/whl/cpu
mkdir -p "$PREFIX/models/docling"
"$PREFIX/app/.venv/bin/docling-tools" models download -o "$PREFIX/models/docling"

export KONTUR_ROOT="$PREFIX"

if [[ "$SKIP_OLLAMA" -ne 1 ]]; then
  if [[ "$PULL_MODELS" -eq 1 ]]; then
    "$PREFIX/scripts/setup-ollama-user.sh" --pull
  else
    "$PREFIX/scripts/setup-ollama-user.sh" || {
      echo "Ollama unit was not started. Install Ollama, then run:" >&2
      echo "  $PREFIX/scripts/setup-ollama-user.sh --pull" >&2
    }
  fi
fi

"$PREFIX/scripts/install-assistant-service.sh"
"$PREFIX/scripts/install-assistant-autostart.sh"

if [[ "$ENABLE_LINGER" -eq 1 ]]; then
  if command -v loginctl >/dev/null 2>&1; then
    loginctl enable-linger "$USER" >/dev/null 2>&1 || \
      sudo loginctl enable-linger "$USER" || true
  fi
fi

say
say "KONTUR-PF installed in $PREFIX"
say "Open http://127.0.0.1:8000/"
say "Put office documents into $PREFIX/archive"
say "If models are missing: $PREFIX/scripts/setup-ollama-user.sh --pull"
