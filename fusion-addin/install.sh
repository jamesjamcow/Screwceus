#!/usr/bin/env bash
# Link the Screwceus bridge add-in into Fusion's add-ins folder (or remove the link).
#
#   ./install.sh             install (symlink; edits in this repo are live after an add-in restart)
#   ./install.sh --uninstall remove the symlink
#
# Override the destination folder with FUSION_ADDINS_DIR=/path/to/AddIns.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/ScrewceusBridge"
ADDINS_DIR="${FUSION_ADDINS_DIR:-$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns}"
DEST="$ADDINS_DIR/ScrewceusBridge"

usage() {
  echo "usage: $0 [--install|--uninstall]" >&2
  exit 2
}

install() {
  if [[ ! -f "$SRC/ScrewceusBridge.py" || ! -f "$SRC/ScrewceusBridge.manifest" ]]; then
    echo "error: add-in sources not found in $SRC" >&2
    exit 1
  fi
  if [[ -L "$DEST" ]]; then
    if [[ "$(readlink "$DEST")" == "$SRC" ]]; then
      echo "already installed: $DEST -> $SRC"
      return
    fi
    echo "replacing old link $DEST -> $(readlink "$DEST")"
    rm "$DEST"
  elif [[ -e "$DEST" ]]; then
    echo "error: $DEST exists and is not a symlink; move it away first" >&2
    exit 1
  fi
  mkdir -p "$ADDINS_DIR"
  ln -s "$SRC" "$DEST"
  echo "installed: $DEST -> $SRC"
  echo "In Fusion: Utilities > Add-Ins > Scripts and Add-Ins > Add-Ins tab > ScrewceusBridge > Run (tick 'Run on Startup')."
}

uninstall() {
  if [[ -L "$DEST" ]]; then
    rm "$DEST"
    echo "removed: $DEST"
  elif [[ -e "$DEST" ]]; then
    echo "error: $DEST is not a symlink made by this script; remove it by hand" >&2
    exit 1
  else
    echo "not installed: $DEST"
  fi
}

case "${1:---install}" in
  --install | install) install ;;
  --uninstall | uninstall) uninstall ;;
  -h | --help) usage ;;
  *) usage ;;
esac
