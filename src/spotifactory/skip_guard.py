"""Stop a skip storm before Spotify signs the box out.

Seen on a beta box on 2026-12-14: after an album ended and Spotify's
autoplay took over, every track Soloist started ended about 0.4 s later,
about 1,500 tracks in 14 minutes, until Spotify logged the speaker out and
it needed picking in the Spotify app again. Nothing on the box asked for
those skips.

So while the box's own player runs, this watches which track it's on
(`soloist ctl now`, once a second) and pauses it when too many different
tracks go by too quickly. Normal listening changes track every few minutes;
even fast manual skipping stays under the limit.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

_TRACK = re.compile(r"spotify:(?:track|episode):[A-Za-z0-9]+")

WINDOW_SECS = 15.0
MAX_TRACKS = 6          # different tracks within the window that count as a storm
POLL_SECS = 1.0
COOLDOWN_SECS = 60.0    # after pausing, give the listener time to start again


class SkipGuard:
    """Counts track changes; `seen()` says when to pause. Pure logic, so it
    can be tested without Soloist."""

    def __init__(self, window: float = WINDOW_SECS, max_tracks: int = MAX_TRACKS):
        self.window = window
        self.max_tracks = max_tracks
        self._changes: deque[float] = deque()
        self._last: str | None = None

    def seen(self, track: str | None, now: float) -> bool:
        """Record the track playing at `now`. True when it's a storm."""
        if track and track != self._last:
            self._last = track
            self._changes.append(now)
        while self._changes and now - self._changes[0] > self.window:
            self._changes.popleft()
        return len(self._changes) >= self.max_tracks

    def reset(self) -> None:
        self._changes.clear()


def current_track(output: str) -> str | None:
    """The track URI in `soloist ctl now` output, whatever its layout."""
    found = _TRACK.search(output or "")
    return found.group(0) if found else None


def _run(stop: threading.Event) -> None:
    from spotifactory import player_login
    guard = SkipGuard()
    while not stop.wait(POLL_SECS):
        result = player_login._ctl("now", timeout=5.0)
        if result is None or result.returncode != 0:
            continue                    # not running or not signed in: nothing playing
        if guard.seen(current_track(result.stdout), time.monotonic()):
            print(f"[player] skip storm ({guard.max_tracks}+ tracks in "
                  f"{guard.window:.0f} s), paused", flush=True)
            player_login._ctl("pause")
            guard.reset()
            stop.wait(COOLDOWN_SECS)


_stop: threading.Event | None = None


def start() -> None:
    """Watch the box's player in the background (once)."""
    global _stop
    if _stop is not None:
        return
    _stop = threading.Event()
    threading.Thread(target=_run, args=(_stop,), daemon=True, name="skip-guard").start()
