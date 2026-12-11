#!/bin/sh
# One-time setup so Beta Blocker can redirect the machine's web traffic while it runs (Linux).
#
#   sudo scripts/transparent.sh install [user]   group + root helper + passwordless sudo for it
#   sudo scripts/transparent.sh uninstall
#
# Afterwards just start `beta-blocker` (tray icon): it enables the redirect when it starts and
# removes it when you choose Quit (or if it crashes). Nothing runs at boot.
set -eu

GROUP=beta-blocker
HELPER_DIR=/usr/local/lib/beta-blocker
HELPER=$HELPER_DIR/fw-helper
SUDOERS=/etc/sudoers.d/beta-blocker
HERE=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }

case "${1:-}" in
  install)
    command -v nft >/dev/null || { echo "nft (nftables) not found" >&2; exit 1; }
    U="${2:-${SUDO_USER:-}}"
    [ -n "$U" ] || { echo "usage: $0 install <user>" >&2; exit 1; }
    getent group "$GROUP" >/dev/null || groupadd --system "$GROUP"
    id -nG "$U" | tr ' ' '\n' | grep -qx "$GROUP" || usermod -aG "$GROUP" "$U"
    install -d -m 755 -o root -g root "$HELPER_DIR"
    install -m 755 -o root -g root "$HERE/fw-helper" "$HELPER"
    TMP=$(mktemp)
    cat > "$TMP" <<SUDO
# Beta Blocker: lets $U load/remove the web redirect without a password (nothing else).
$U ALL=(root) NOPASSWD: $HELPER up [0-9]*, $HELPER down
SUDO
    visudo -cf "$TMP" >/dev/null || { rm -f "$TMP"; echo "invalid sudoers entry" >&2; exit 1; }
    install -m 440 -o root -g root "$TMP" "$SUDOERS"
    rm -f "$TMP"
    echo "installed. Start the app with: beta-blocker   (a tray icon appears; Quit turns everything off)"
    ;;
  uninstall)
    "$HELPER" down 2>/dev/null || true
    rm -f "$SUDOERS" "$HELPER"
    rmdir "$HELPER_DIR" 2>/dev/null || true
    echo "removed (group $GROUP left in place; remove with: groupdel $GROUP)"
    ;;
  *)
    sed -n '2,9p' "$0"; exit 1 ;;
esac
