#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ID="io.github.dhruvinkhant333.Zephyr"
SPEC_FILE="$ROOT_DIR/packaging/zephyr.spec"
DESKTOP_SRC="$ROOT_DIR/packaging/${APP_ID}.desktop"
META_SRC="$ROOT_DIR/packaging/${APP_ID}.metainfo.xml"
ICON_SRC="$ROOT_DIR/src/zephyr/assets/${APP_ID}.svg"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [[ -x "$ROOT_DIR/.venv/bin/python" && -z "${PYTHON_BIN_EXPLICIT:-}" ]]; then
    if "$ROOT_DIR/.venv/bin/python" -c "import PyInstaller" >/dev/null 2>&1; then
        PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
    fi
fi

VERSION="$("$PYTHON_BIN" - <<'PY' "$ROOT_DIR/src/zephyr/__init__.py"
import re, sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8")
m = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
if not m:
    raise SystemExit("Unable to parse __version__ from src/zephyr/__init__.py")
print(m.group(1))
PY
)"

APPIMAGETOOL="${APPIMAGETOOL:-appimagetool}"
if ! command -v "$APPIMAGETOOL" >/dev/null 2>&1 && [[ ! -x "$APPIMAGETOOL" ]]; then
    echo "appimagetool not found. Set APPIMAGETOOL=/path/to/appimagetool-x86_64.AppImage" >&2
    exit 1
fi

BUILD_DIR="$ROOT_DIR/build"
DIST_DIR="$ROOT_DIR/dist"
APPDIR="$BUILD_DIR/Zephyr.AppDir"
OUT_APPIMAGE="$DIST_DIR/Zephyr-${VERSION}-x86_64.AppImage"

rm -rf -- "$APPDIR" "$DIST_DIR/zephyr"
mkdir -p "$BUILD_DIR" "$DIST_DIR"

echo "Building PyInstaller bundle for Zephyr v${VERSION}..."
"$PYTHON_BIN" -m PyInstaller \
    --noconfirm \
    --clean \
    --distpath "$DIST_DIR" \
    --workpath "$BUILD_DIR/pyinstaller" \
    "$SPEC_FILE"

echo "Assembling AppDir at $APPDIR..."
mkdir -p \
    "$APPDIR/usr/bin" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps" \
    "$APPDIR/usr/share/metainfo"

cp -a "$DIST_DIR/zephyr/." "$APPDIR/usr/bin/"
cp "$DESKTOP_SRC" "$APPDIR/${APP_ID}.desktop"
cp "$DESKTOP_SRC" "$APPDIR/usr/share/applications/${APP_ID}.desktop"
cp "$ICON_SRC" "$APPDIR/${APP_ID}.svg"
cp "$ICON_SRC" "$APPDIR/.DirIcon"
cp "$ICON_SRC" "$APPDIR/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
cp "$META_SRC" "$APPDIR/usr/share/metainfo/${APP_ID}.metainfo.xml"

cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$HERE/usr/bin/zephyr" "$@"
EOF
chmod 0755 "$APPDIR/AppRun"

echo "Packaging AppImage: $OUT_APPIMAGE..."
rm -f -- "$OUT_APPIMAGE"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" "$APPDIR" "$OUT_APPIMAGE"
chmod 0755 "$OUT_APPIMAGE"

echo "Writing SHA256SUMS.txt..."
(
    cd "$DIST_DIR"
    sha256sum "$(basename "$OUT_APPIMAGE")" > SHA256SUMS.txt
)

echo "Built $OUT_APPIMAGE"
cat "$DIST_DIR/SHA256SUMS.txt"
