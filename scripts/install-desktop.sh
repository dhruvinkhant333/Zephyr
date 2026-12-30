#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ID="io.github.dhruvinkhant333.Zephyr"
LEGACY_APP_ID="org.leoworld.ControlCenter"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"

APP_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
META_DIR="$DATA_HOME/metainfo"

DESKTOP_SRC="$ROOT_DIR/packaging/${APP_ID}.desktop"
ICON_SRC="$ROOT_DIR/src/zephyr/assets/${APP_ID}.svg"
META_SRC="$ROOT_DIR/packaging/${APP_ID}.metainfo.xml"

DESKTOP_DEST="$APP_DIR/${APP_ID}.desktop"
ICON_DEST="$ICON_DIR/${APP_ID}.svg"
META_DEST="$META_DIR/${APP_ID}.metainfo.xml"

EXEC_BIN="$ROOT_DIR/.venv/bin/zephyr"
if [[ ! -x "$EXEC_BIN" ]]; then
    EXEC_BIN="zephyr"
fi

FORCE=0
if [[ "${1:-}" == "--force" ]]; then
    FORCE=1
fi

check_target() {
    local target="$1"
    if [[ -e "$target" && "$FORCE" -ne 1 ]]; then
        echo "Refusing to overwrite existing file without --force: $target" >&2
        exit 1
    fi
}

check_target "$DESKTOP_DEST"
check_target "$ICON_DEST"
check_target "$META_DEST"

mkdir -p "$APP_DIR" "$ICON_DIR" "$META_DIR"

sed "s|^Exec=.*|Exec=${EXEC_BIN}|" "$DESKTOP_SRC" > "$DESKTOP_DEST"
chmod 0644 "$DESKTOP_DEST"

cp "$ICON_SRC" "$ICON_DEST"
chmod 0644 "$ICON_DEST"

cp "$META_SRC" "$META_DEST"
chmod 0644 "$META_DEST"

# Remove obsolete legacy desktop integration filenames if present.
rm -f -- \
    "$APP_DIR/${LEGACY_APP_ID}.desktop" \
    "$ICON_DIR/${LEGACY_APP_ID}.svg" \
    "$META_DIR/${LEGACY_APP_ID}.metainfo.xml"

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$DESKTOP_DEST"
fi

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Installed user desktop integration for $APP_ID under $DATA_HOME"
