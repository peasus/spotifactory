#!/usr/bin/env bash
# Fetch Spotify Soloist, the box's Spotify player, from Spotify. Spotify
# doesn't allow passing its builds on, so every box downloads its own, and
# each build stops working 90 days after it was made: upgrade.sh runs this on
# every update and update.sh on every nightly check. It only downloads when
# Spotify's current build differs from the one installed (its ETag), then
# restarts the player if it's running. Never fails the caller: a box keeps
# the build it has, and tries again next time.
#   sudo bash deploy/soloist-install.sh APP_USER
set -uo pipefail

APP_USER="${1:-${SUDO_USER:-spotifactory}}"
DIR=/opt/soloist
case "$(uname -m)" in
  aarch64|arm64) ARCH=arm64 ;;
  x86_64)        ARCH=x86_64 ;;
  *) echo "  Soloist: no build for $(uname -m) (it needs a 64-bit OS)"; exit 0 ;;
esac
URL="https://soloist-builds.spotifycdn.com/soloist_release_${ARCH}.tar.gz"

ETAG="$(curl -fsSIL --max-time 20 "$URL" | tr -d '\r' \
        | awk 'tolower($1)=="etag:" {print $2}' | tail -1 | tr -d '"')"
if [ -z "$ETAG" ]; then
  echo "  Soloist: can't reach Spotify's download; keeping the build this box has"
  exit 0
fi
if [ -x "$DIR/soloist" ] && [ "$(cat "$DIR/etag" 2> /dev/null)" = "$ETAG" ]; then
  exit 0
fi

echo "==> Downloading Spotify Soloist (the box's Spotify player)..."
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# Some connections drop part-way through (seen at a friend's house): resume.
for _ in 1 2 3 4 5 6; do
  curl -fsSL --max-time 300 -C - -o "$TMP/soloist.tar.gz" "$URL" && break
  sleep 3
done
# Spotify's ETag is the archive's MD5: a short or corrupted download shows.
if [[ "$ETAG" =~ ^[0-9a-f]{32}$ ]] && [ "$(md5sum "$TMP/soloist.tar.gz" 2> /dev/null | cut -d' ' -f1)" != "$ETAG" ]; then
  echo "  WARNING: Soloist download incomplete; keeping the build this box has"
  exit 0
fi
mkdir -p "$TMP/x"
if ! tar -xzf "$TMP/soloist.tar.gz" -C "$TMP/x"; then
  echo "  WARNING: couldn't unpack Soloist; keeping the build this box has"
  exit 0
fi
BIN="$(find "$TMP/x" -type f -name soloist | head -1)"
if [ -z "$BIN" ] || ! "$BIN" --version > /dev/null 2>&1; then
  echo "  WARNING: the new Soloist build doesn't run here; keeping the build this box has"
  exit 0
fi
install -d -m 755 "$DIR"
install -m 755 "$BIN" "$DIR/soloist.new"
mv -f "$DIR/soloist.new" "$DIR/soloist"
for f in CHANGELOG.md THIRD_PARTY_LICENSES.txt; do
  SRC="$(find "$TMP/x" -type f -name "$f" | head -1)"
  [ -n "$SRC" ] && install -m 644 "$SRC" "$DIR/$f"
done
echo "$ETAG" > "$DIR/etag"
echo "  $("$DIR/soloist" --version 2>&1 | head -1)"

# A running player keeps the old build until it restarts.
APP_UID="$(id -u "$APP_USER" 2> /dev/null)" || exit 0
runuser -u "$APP_USER" -- env XDG_RUNTIME_DIR="/run/user/$APP_UID" \
  systemctl --user try-restart soloist > /dev/null 2>&1 || true
exit 0
