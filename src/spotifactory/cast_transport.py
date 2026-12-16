"""Pause and skip on a Cast speaker without waiting out its buffer.

The speaker holds seconds of the box's audio (cast_buffer.py's head start,
plus its own buffer), so on its own it would keep playing the old song for
that long after a pause or a skip. Soloist reports each change within
~0.1-0.3 s on `soloist ctl trace` (measured 2026-12-15), so the box acts at
once:

  * paused: stop the speaker (silent in ~0.05 s);
  * playing again after that, or a skip, "previous" or a seek while playing:
    stop the speaker, forget the buffered audio, and cast again once the
    head start of the new audio is in.

A track that ends by itself leads straight into the next one in the same
stream, so that changes nothing (Soloist reports its track_changed at the
very end of the old track).
"""
from __future__ import annotations

import json

STOP = "stop"
RESTART = "restart"

_END_SLACK_MS = 3000       # a track change this close to the end is the track ending
_JUMP_MS = 3000            # a position this far from where it should be is a seek


def parse(line: str) -> dict | None:
    """The JSON event in a `soloist ctl trace` line, or None."""
    start = line.find("{")
    if start < 0:
        return None
    try:
        event = json.loads(line[start:])
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _duration_ms(item) -> int | None:
    try:
        return int(item["decorations"]["playback"]["duration_ms"])
    except (KeyError, TypeError, ValueError):
        return None


class Transport:
    """Turns Soloist's events into what to do with the Cast speaker. Pure
    logic: feed() it events (with the box's clock in ms), act on what it
    returns."""

    def __init__(self) -> None:
        self.stopped = False        # we stopped the speaker for a pause
        self.status: str | None = None
        self.duration_ms: int | None = None
        self.pos_ms: int | None = None
        self.pos_at: float | None = None    # our clock (ms) at pos_ms
        self.speed = 0.0

    def _position(self, now_ms: float) -> int | None:
        if self.pos_ms is None or self.pos_at is None:
            return None
        return int(self.pos_ms + (now_ms - self.pos_at) * self.speed)

    def feed(self, event: dict, now_ms: float) -> str | None:
        kind = event.get("type")
        if kind == "playback_changed":
            status = event.get("status")
            self.status = status
            if status == "paused":
                if not self.stopped:
                    self.stopped = True
                    return STOP
                return None
            if status == "playing" and self.stopped:
                self.stopped = False
                return RESTART
            return None
        if kind == "playback_state":
            # The first one, sent on connecting, tells where a track already
            # playing is. Later ones come with a position_sync of their own,
            # which is where jumps are caught, so they don't move it.
            duration = _duration_ms(event.get("item"))
            if duration is not None:
                self.duration_ms = duration
            if self.status is None:
                self.status = event.get("status")
            pos = event.get("position")
            if self.pos_ms is None and isinstance(pos, dict):
                try:
                    self.pos_ms, self.pos_at = int(pos["position_ms"]), now_ms
                    self.speed = float(pos.get("speed", 0))
                except (KeyError, TypeError, ValueError):
                    pass
            return None
        if kind == "track_changed":
            position = self._position(now_ms)
            # Not knowing where the old track was (the follower started part
            # way through it) counts as it ending: a missed skip only means
            # the new song comes after the speaker's buffer, while a wrong
            # restart would silence an ordinary song change.
            ended = (self.duration_ms is None or position is None
                     or position >= self.duration_ms - _END_SLACK_MS)
            self.duration_ms = _duration_ms(event.get("item"))
            self.pos_ms, self.pos_at = 0, now_ms
            if ended or self.stopped:
                return None         # ended by itself, or resuming will recast
            return RESTART
        if kind == "position_sync":
            # Soloist nests them: {"position": {"position_ms", "timestamp_ms", "speed"}}
            pos = event.get("position") if isinstance(event.get("position"), dict) else event
            try:
                new = int(pos["position_ms"])
                speed = float(pos.get("speed", 1))
            except (KeyError, TypeError, ValueError):
                return None
            expected = self._position(now_ms)
            self.pos_ms, self.pos_at, self.speed = new, now_ms, speed
            # After a seek or "previous" the first position comes with speed 0
            # (buffering), so any speed counts; a pause doesn't.
            if (expected is not None and abs(new - expected) > _JUMP_MS
                    and not self.stopped and self.status != "paused"):
                return RESTART
            return None
        return None
