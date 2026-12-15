"""The box's own Spotify player: Spotify Soloist, Spotify's official headless
Spotify Connect speaker (https://github.com/spotify/soloist).

It replaced Raspotify (librespot) in December 2026, when Spotify stopped
handing librespot the keys to play tracks for accounts that hadn't used it
before (librespot issue #1649), which made librespot useless for new boxes.

Soloist needs two things before it plays, both done once per box:

1. An API key. Spotify issues them per person, from a Premium account, and
   asks that they aren't shared: someone in the box's household makes one at
   developer.spotify.com/dashboard/soloist (log in, Generate, Copy) and pastes
   it on the setup page (deploy/relay/worker.js). The box stores it with
   `soloist setup-api-key`, which keeps it in Soloist's data folder.
2. A Spotify sign-in, which Soloist only takes over Spotify Connect: pick
   "Spotifactory" in the Spotify app's speaker list once. Soloist keeps the
   session and signs itself in on every start after that.

The binary isn't shipped with the box (Spotify doesn't allow that): the
updater downloads it from Spotify (deploy/soloist-install.sh), and again
whenever Spotify publishes a new build, since each build stops working 90 days
after it was made. The player runs as a user service (deploy/soloist.service)
in the session that also runs PipeWire, as Raspotify did.
"""
from __future__ import annotations

import os
import re
import subprocess
import time

from spotifactory import services

SOLOIST = "/opt/soloist/soloist"          # deploy/soloist-install.sh
DATA_DIR = "~/.local/share/soloist"       # deploy/soloist.service --data-dir
KEY_MARKER = "~/.config/spotifactory/soloist-key-set"   # the service starts once it exists
WS_ADDR = "127.0.0.1:8765"                # deploy/soloist.service --ws (this box only)
KEY_URL = "https://developer.spotify.com/dashboard/soloist"

# Keys start "spak_"; anything else pasted (a URL, half a key) is turned down
# before it reaches Soloist.
_KEY = re.compile(r"^spak_[A-Za-z0-9_\-]{8,256}$")


def _path(p: str) -> str:
    return os.path.expanduser(p)


def installed() -> bool:
    return os.path.exists(SOLOIST)


def valid_key(key: str) -> bool:
    return bool(_KEY.match((key or "").strip()))


def has_key() -> bool:
    """An API key has been saved on this box."""
    return os.path.exists(_path(KEY_MARKER))


def save_key(key: str) -> bool:
    """Store `key` in Soloist's data folder (`soloist setup-api-key` reads it
    from stdin, so it never shows in a process list or a log), then (re)start
    the player with it. False if it isn't a key or Soloist turned it down.

    The running player keeps a lock on the data folder, and setup-api-key
    refuses to write while it does ("cannot lock data directory"), so the
    player is stopped first and started again afterwards either way: a box
    that already had a key keeps playing with it when the new one fails."""
    key = (key or "").strip()
    if not valid_key(key) or not installed():
        return False
    os.makedirs(_path(DATA_DIR), exist_ok=True)
    services.stop_player()
    try:
        result = subprocess.run([SOLOIST, "setup-api-key", "--data-dir", _path(DATA_DIR)],
                                input=key + "\n", capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[player] couldn't save the Soloist key: {e}", flush=True)
        services.restart_player()
        return False
    if result.returncode != 0:
        # Soloist's message names the problem (never the key itself).
        why = (result.stderr or result.stdout or "").strip()
        print(f"[player] Soloist didn't take the key (exit {result.returncode}): {why}", flush=True)
        services.restart_player()
        return False
    marker = _path(KEY_MARKER)
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    with open(marker, "w") as f:
        f.write("1\n")
    services.restart_player()
    print("[player] Soloist key saved", flush=True)
    return True


def _ctl(*args: str, timeout: float = 10.0) -> subprocess.CompletedProcess | None:
    if not installed():
        return None
    try:
        return subprocess.run([SOLOIST, "ctl", "-w", WS_ADDR, *args],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[player] soloist ctl {' '.join(args)}: {e}", flush=True)
        return None


def signed_in() -> bool:
    """Soloist is running and signed in to Spotify. `soloist ctl` exits 0 when
    it is, 2 when it can't reach the player, 3 when it isn't signed in."""
    result = _ctl("status")
    return result is not None and result.returncode == 0


def needs_setup(settle_secs: float = 12.0) -> str | None:
    """What the player still needs: "key", "sign_in", or None when it's
    ready (or when Soloist isn't installed yet: the updater fetches it)."""
    if not installed():
        return None
    if not has_key():
        return "key"
    # Soloist restores its saved session a few seconds after it starts.
    deadline = time.monotonic() + settle_secs
    while True:
        if signed_in():
            return None
        if time.monotonic() >= deadline:
            return "sign_in"
        time.sleep(2.0)


def wait_for_sign_in(cancelled, timeout: float = 600.0, interval: float = 2.0) -> bool:
    """Wait until someone picks the box in a Spotify app (or `cancelled()`)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not cancelled():
        if signed_in():
            return True
        time.sleep(interval)
    return False
