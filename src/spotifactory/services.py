"""The box's own audio receiver for the chosen music service.

Spotify mode runs Spotify Soloist (Spotify's own Spotify Connect speaker,
player_login.py). Music
Assistant mode runs Squeezelite instead, so the box's Bluetooth speaker shows
up in Music Assistant as a player called "Spotifactory" and nothing on the box
talks to Spotify. Both are user services in the autologin session that also
runs PipeWire (deploy/setup.sh and deploy/upgrade.sh install them); only one
runs at a time, so they never play over each other.
"""
from __future__ import annotations

import subprocess
import sys

PLAYER = "soloist"
RASPOTIFY = "raspotify"      # the player before Soloist: turned off where it's still installed
SQUEEZELITE = "squeezelite"


def _systemctl_user(*args: str) -> bool:
    if not sys.platform.startswith("linux"):
        print(f"[services] not on the Pi, skipping systemctl --user {' '.join(args)}", flush=True)
        return False
    try:
        result = subprocess.run(["systemctl", "--user", *args],
                                capture_output=True, text=True, timeout=30)
    except Exception as e:
        print(f"[services] systemctl --user {' '.join(args)}: {e}", flush=True)
        return False
    if result.returncode != 0:
        print(f"[services] systemctl --user {' '.join(args)} failed: "
              f"{(result.stderr or result.stdout).strip()}", flush=True)
        return False
    return True


def apply(backend_name: str) -> None:
    """Run the receiver `backend_name` needs and stop the other one. Kept
    across reboots (enable/disable). Restarts Squeezelite so a new server
    address (MA_SERVER_HOST in .env) takes effect."""
    from spotifactory.backend import MUSIC_ASSISTANT
    _systemctl_user("daemon-reload")         # upgrade.sh may have just installed a unit
    _retire_raspotify()
    if backend_name == MUSIC_ASSISTANT:
        _systemctl_user("disable", "--now", PLAYER)
        _systemctl_user("enable", SQUEEZELITE)
        _systemctl_user("restart", SQUEEZELITE)
    else:
        _systemctl_user("disable", "--now", SQUEEZELITE)
        # It waits for an API key (soloist.service's ConditionPathExists), so
        # enabling it before setup is harmless.
        _systemctl_user("enable", "--now", PLAYER)


def _retire_raspotify() -> None:
    """Boxes set up before Soloist still have Raspotify: stop it for good, so
    two "Spotifactory" speakers don't show up in the Spotify app."""
    import os
    unit = os.path.expanduser("~/.config/systemd/user/raspotify.service")
    if os.path.exists(unit):
        _systemctl_user("disable", "--now", RASPOTIFY)


def stop_player() -> bool:
    """Stop the box's Spotify player, e.g. so a new API key can be saved
    (Soloist locks its data folder while it runs)."""
    return _systemctl_user("stop", PLAYER)


def restart_player() -> bool:
    """Restart the box's Spotify player, e.g. after it got its API key."""
    _systemctl_user("reset-failed", PLAYER)
    return _systemctl_user("restart", PLAYER)
