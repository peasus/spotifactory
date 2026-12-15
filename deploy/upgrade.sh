#!/usr/bin/env bash
# Bring the system in line with this checkout: the systemd units, the sudo
# rule and the boot config. Idempotent; setup.sh runs it, and so does every auto-update, so a
# change here reaches boxes that are already out in the world.
#   sudo bash deploy/upgrade.sh APP_USER
set -euo pipefail

APP_USER="${1:-${SUDO_USER:-spotifactory}}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_UID="$(id -u "$APP_USER")"

# The unit files are written for user spotifactory, uid 1000, the repo in its
# home: patch them to this box's.
install_unit() {
  local tmp
  tmp="$(mktemp)"
  sed -e "s|User=spotifactory|User=$APP_USER|g" \
      -e "s|/home/spotifactory/spotifactory|$REPO_DIR|g" \
      -e "s|/run/user/1000|/run/user/$APP_UID|g" \
      -e "s|update.sh spotifactory|update.sh $APP_USER|g" \
      "$REPO_DIR/deploy/$1" > "$tmp"
  install -m 644 "$tmp" "/etc/systemd/system/$1"
  rm -f "$tmp"
}
for unit in spotifactory.service spotifactory-splash.service spotifactory-update.service spotifactory-update.timer; do
  install_unit "$unit"
done
systemctl daemon-reload
systemctl enable --quiet spotifactory spotifactory-splash
systemctl enable --quiet --now spotifactory-update.timer

SUDO_USER="$APP_USER" bash "$REPO_DIR/deploy/sudoers.sh"

# WiFi setup (tasks/wifi_setup): the app drives NetworkManager itself, and
# its hotspot answers every DNS name so phones open the setup page.
install -d /etc/polkit-1/rules.d /etc/NetworkManager/dnsmasq-shared.d
PK_TMP="$(mktemp)"
sed -e "s|subject.user === \"spotifactory\"|subject.user === \"$APP_USER\"|" \
    "$REPO_DIR/deploy/nm-polkit.rules" > "$PK_TMP"
install -m 644 "$PK_TMP" /etc/polkit-1/rules.d/50-spotifactory-networkmanager.rules
rm -f "$PK_TMP"
install -m 644 "$REPO_DIR/deploy/nm-captive-dns.conf" /etc/NetworkManager/dnsmasq-shared.d/spotifactory-captive.conf

# Logs that survive a reboot, so a box that failed elsewhere can be diagnosed.
install -d /etc/systemd/journald.conf.d /var/log/journal
install -m 644 "$REPO_DIR/deploy/journald.conf" /etc/systemd/journald.conf.d/spotifactory.conf
systemd-tmpfiles --create --prefix /var/log/journal > /dev/null 2>&1 || true
systemctl restart systemd-journald || true

# Squeezelite: the box's player in Music Assistant mode (advanced; Menu >
# Music Source). Installed everywhere but off: the app turns it on and
# Soloist off when that mode is chosen. A failure here (no network for apt)
# mustn't fail the update; it's tried again next time.
if ! command -v squeezelite > /dev/null; then
  echo "==> Installing Squeezelite (for Music Assistant mode)..."
  if ! DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends squeezelite; then
    { apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends squeezelite; } \
      || echo "  WARNING: couldn't install squeezelite; Music Assistant mode can't play on this box yet"
  fi
  # The package's own system service plays to ALSA as its own user; ours
  # runs in the PipeWire session instead.
  systemctl disable --now squeezelite > /dev/null 2>&1 || true
fi
# Wi-Fi power saving off (deploy/nm-wifi-powersave.conf): it drops the mDNS
# multicast that Cast and AirPlay speakers are found by. Applied to the live
# interface too, so it takes effect without reconnecting.
WIFI_POWERSAVE_WAS_ON=""
install -m 644 "$REPO_DIR/deploy/nm-wifi-powersave.conf" /etc/NetworkManager/conf.d/spotifactory-wifi-powersave.conf
if command -v iw > /dev/null && iw dev wlan0 get power_save 2> /dev/null | grep -q ": on"; then
  iw dev wlan0 set power_save off && WIFI_POWERSAVE_WAS_ON=1 && echo "==> Wi-Fi power saving off"
fi

# pactl: the app moves audio between the Bluetooth speaker and the Cast /
# AirPlay pipe with it (PipeWire's PulseAudio commands; pipewire-pulse alone
# doesn't include the command).
if ! command -v pactl > /dev/null; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends pulseaudio-utils \
    || { apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends pulseaudio-utils; } \
    || echo "  WARNING: couldn't install pactl (pulseaudio-utils)"
fi

# OwnTone: streams the box's audio on to Google Cast and AirPlay speakers
# (src/spotifactory/owntone.py), from its own apt repo. Like Squeezelite, a
# failure here mustn't fail the update; it's tried again next time.
OWNTONE_LIST=/etc/apt/sources.list.d/owntone.list
OWNTONE_KEY=/usr/share/keyrings/owntone-archive-keyring.gpg
OWNTONE_REPO=https://raw.githubusercontent.com/owntone/owntone-apt/refs/heads/master/repo/rpi
if ! command -v owntone > /dev/null; then
  echo "==> Installing OwnTone (for Cast and AirPlay speakers)..."
  CODENAME="$(. /etc/os-release && echo "${VERSION_CODENAME:-}")"
  command -v gpg > /dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q gnupg || true
  if [ -n "$CODENAME" ] \
     && curl -fsSL "$OWNTONE_REPO/owntone.gpg" | gpg --dearmor --yes --output "$OWNTONE_KEY" \
     && curl -fsSL -o "$OWNTONE_LIST" "$OWNTONE_REPO/owntone-$CODENAME.list" \
     && apt-get update -q \
     && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends owntone; then
    :
  else
    echo "  WARNING: couldn't install OwnTone; Cast and AirPlay speakers won't be listed yet"
  fi
fi
if command -v owntone > /dev/null; then
  # The Raspberry Pi package runs OwnTone as root; ours runs it as its own
  # user (deploy/owntone.conf), which the package doesn't create.
  id owntone > /dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin owntone
  install -d -o owntone -g owntone /var/cache/owntone
  chown -R owntone:owntone /var/cache/owntone
  touch /var/log/owntone.log && chown owntone:owntone /var/log/owntone.log
  # Don't hold up a reboot or shutdown for 90 s (deploy/owntone-stop.conf).
  install -d /etc/systemd/system/owntone.service.d
  if ! cmp -s "$REPO_DIR/deploy/owntone-stop.conf" /etc/systemd/system/owntone.service.d/spotifactory-stop.conf; then
    install -m 644 "$REPO_DIR/deploy/owntone-stop.conf" /etc/systemd/system/owntone.service.d/spotifactory-stop.conf
    systemctl daemon-reload
  fi
  # Speakers missed while multicast was being dropped show up after a restart.
  OWNTONE_RESTART="$WIFI_POWERSAVE_WAS_ON"
  if ! cmp -s "$REPO_DIR/deploy/owntone.conf" /etc/owntone.conf; then
    install -m 644 "$REPO_DIR/deploy/owntone.conf" /etc/owntone.conf
    OWNTONE_RESTART=1
  fi
  # The pipe the box's audio reaches OwnTone through: written by the app's
  # PipeWire session, read by OwnTone's own user.
  install -d -m 755 /srv/music
  if [ ! -p /srv/music/spotifactory ]; then
    rm -f /srv/music/spotifactory
    mkfifo -m 644 /srv/music/spotifactory
  fi
  chown "$APP_USER:$APP_USER" /srv/music/spotifactory
  systemctl enable --quiet owntone
  systemctl reset-failed owntone > /dev/null 2>&1 || true   # gave up after an earlier bad start
  # Restarted only for a new config, so a nightly update doesn't cut off music.
  if [ -n "$OWNTONE_RESTART" ]; then
    systemctl restart owntone || echo "  WARNING: OwnTone didn't start"
  else
    systemctl start owntone || echo "  WARNING: OwnTone didn't start"
  fi
fi

USER_HOME="$(getent passwd "$APP_USER" | cut -d: -f6)"
USER_UNITS="$USER_HOME/.config/systemd/user"
install -d -o "$APP_USER" -g "$APP_USER" "$USER_HOME/.config" "$USER_HOME/.config/systemd" "$USER_UNITS"
# Spotify Soloist, the box's Spotify player (replaced Raspotify): fetched from
# Spotify on every update, since its builds expire. The app turns it on
# (services.py) and turns Raspotify off where it's still installed.
bash "$REPO_DIR/deploy/soloist-install.sh" "$APP_USER" || true
install -m 644 -o "$APP_USER" -g "$APP_USER" "$REPO_DIR/deploy/soloist.service" "$USER_UNITS/soloist.service"

SQ_TMP="$(mktemp)"
sed -e "s|/home/spotifactory/spotifactory|$REPO_DIR|g" "$REPO_DIR/deploy/squeezelite.service" > "$SQ_TMP"
install -m 644 -o "$APP_USER" -g "$APP_USER" "$SQ_TMP" "$USER_UNITS/squeezelite.service"
rm -f "$SQ_TMP"

# The OLED's I2C bus at 400 kHz (the Pi's default is 100): a full screen
# update takes 38 ms instead of 159, and the app reads the buttons in the
# same loop. The screen is the only thing on this bus. Takes effect at the
# next boot.
BOOT_CONFIG=/boot/firmware/config.txt
[ -f "$BOOT_CONFIG" ] || BOOT_CONFIG=/boot/config.txt
if [ -f "$BOOT_CONFIG" ] && ! grep -q "^dtparam=i2c_arm_baudrate=" "$BOOT_CONFIG"; then
  echo "dtparam=i2c_arm_baudrate=400000" >> "$BOOT_CONFIG"
  echo "==> I2C at 400 kHz from the next reboot"
fi
