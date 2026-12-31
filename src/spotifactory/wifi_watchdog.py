"""Rejoin the saved WiFi when NetworkManager has given up on it.

NetworkManager reconnects by itself after most drops, but not after a failed
WPA handshake: it takes that for a wrong password, waits for someone to type a
new one, and never tries again. One bad handshake while a box moved between
two access points of the same network kept it offline for 44 hours, with the
right password saved all along (Andy, December 2026). NetworkManager 1.58
retries first, but Raspberry Pi OS has 1.52, and 1.58 still gives up in the
end. Its block only covers connecting by itself: starting the saved
connection by name still works, so this does that whenever the WiFi has
been down for a while. It leaves the WiFi setup screen's hotspot alone.
"""
from __future__ import annotations

import threading
import time

from spotifactory import wifi

CHECK_SECS = 30.0
DOWN_SECS = 90.0            # longer than NetworkManager takes to reconnect by itself
RETRY_SECS = 60.0           # between tries, doubling up to...
MAX_RETRY_SECS = 600.0      # ...this, while the network is really away


class Watchdog:
    """`check()` once in a while; it rejoins when that's due."""

    def __init__(self) -> None:
        self._down_since: float | None = None
        self._next_try = 0.0
        self._wait = RETRY_SECS

    def check(self, now: float) -> None:
        state = wifi.device_state()
        if state is None or wifi.setup_running():
            self._down_since = None             # can't tell, or being set up by hand
            return
        if state == wifi.CONNECTED:
            if self._down_since is not None:
                print(f"[wifi] back after {now - self._down_since:.0f} s", flush=True)
            self._down_since = None
            return
        if self._down_since is None:
            self._down_since = now
            self._next_try = now + DOWN_SECS
            self._wait = RETRY_SECS
        # Only when NetworkManager is idle: otherwise it's trying already.
        if state != wifi.DISCONNECTED or now < self._next_try:
            return
        print(f"[wifi] down for {now - self._down_since:.0f} s, trying the saved WiFi", flush=True)
        wifi.rejoin_saved()
        self._next_try = time.monotonic() + self._wait
        self._wait = min(self._wait * 2, MAX_RETRY_SECS)


def _run() -> None:
    dog = Watchdog()
    while True:
        time.sleep(CHECK_SECS)
        try:
            dog.check(time.monotonic())
        except Exception as e:                  # never let one bad check end the watch
            print(f"[wifi] watchdog: {e}", flush=True)


def start() -> None:
    threading.Thread(target=_run, daemon=True, name="wifi-watchdog").start()
