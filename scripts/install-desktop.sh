#!/bin/sh
# Add "Beta Blocker" to the application menu (no sudo): run it from dmenu/rofi/launcher when you want it.
#   scripts/install-desktop.sh          install
#   scripts/install-desktop.sh remove
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
FILE="$HOME/.local/share/applications/beta-blocker.desktop"
if [ "${1:-}" = remove ]; then rm -f "$FILE"; exit 0; fi
BIN="$ROOT/.venv/bin/beta-blocker"
[ -x "$BIN" ] || BIN=$(command -v beta-blocker)
mkdir -p "$(dirname "$FILE")"
cat > "$FILE" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Beta Blocker
Comment=Censors nudity in images and videos
Exec=$BIN
Terminal=false
Categories=Utility;
DESKTOP
command -v update-desktop-database >/dev/null && update-desktop-database "$(dirname "$FILE")" || true
echo "installed: $FILE"
