from __future__ import annotations

import sys
import threading
import time

from spotifactory.tasks.base import (
    Cancel,
    Step,
    StepOutcome,
    TaskContext,
)

_POLL_INTERVAL_SECS = 5.0   # how often to refresh now-playing display from Spotify (only while playing)
_SCREEN_OFF_SECS = 600.0    # blank display after this many idle seconds
_CARRY_SECS = 2.0           # after the menu: trust the remembered screen this long for the tag to be seen again
_SHUFFLE_SETTLE_SECS = 3.0  # Spotify can report the old shuffle/repeat state briefly after a change
_POLL_ERROR_LOG_SECS = 60.0  # log failed polls at most this often
# After a skip, ask Spotify again at these delays (seconds): it can take a
# moment to report the new track.
_POLL_AFTER_SKIP_SECS = (0.3, 1.0, 2.0, 3.5)
_POLL_AFTER_TRACK_END_SECS = 0.8   # poll this long after a track should have ended
_PREV_RESTARTS_AFTER_MS = 3_000    # Spotify's "previous" restarts a track played this long


class PlaybackLog:
    """Journal lines for what Spotify does while a tag is down: each track,
    speaker or play/pause change, and tracks that aren't from the tag's album
    (e.g. an Echo dropping into Autoplay mid-album)."""

    def __init__(self) -> None:
        self.reset(None)
        self._error_logged_at = 0.0

    def reset(self, tag_uri: str | None) -> None:
        self._tag_uri = tag_uri
        self._last = None
        self._last_pos = ""

    def update(self, info) -> None:
        key = (info.track_uri, info.is_playing, info.device_name)
        if key != self._last:
            # Autoplay keeps reporting the album as the context, so check the
            # track's own album; for a playlist tag, the context is all there is.
            if not self._tag_uri:
                off = False
            elif self._tag_uri.startswith("spotify:album:"):
                off = info.album_uri != self._tag_uri
            else:
                off = info.context_uri != self._tag_uri
            print(f"[play] {'off-album: ' if off else ''}"
                  f"{'playing' if info.is_playing else 'paused'} #{info.track_number} "
                  f"{info.track_name} - {info.artist_name} ({info.album_name}) "
                  f"| ctx {info.context_uri} | {info.device_name} "
                  f"| at {_secs(info.progress_ms)}/{_secs(info.duration_ms)} "
                  f"| prev last seen {self._last_pos or '-'}", flush=True)
            self._last = key
        self._last_pos = f"{_secs(info.progress_ms)}/{_secs(info.duration_ms)}"

    def nothing(self) -> None:
        if self._last is not None:
            print(f"[play] nothing playing | prev last seen {self._last_pos or '-'}", flush=True)
            self._last = None

    def error(self, e: Exception) -> None:
        now = time.monotonic()
        if now - self._error_logged_at >= _POLL_ERROR_LOG_SECS:
            print(f"[play] poll failed: {type(e).__name__}: {e}", flush=True)
            self._error_logged_at = now


def _secs(ms: int) -> str:
    s = ms // 1000
    return f"{s // 60}:{s % 60:02d}"


# What the home screen showed, kept across a trip to the menu so it comes back
# as it was instead of blank until the reader sees the tag again.
_CARRY_FIELDS = ("status", "artist", "shuffle_active", "repeat_state", "is_playing",
                 "progress_ms", "duration_ms", "progress_at", "track_number",
                 "total_tracks", "album_name", "album_uri", "album_length_ms",
                 "tag_active", "tag_uri")


class HomeScanStep(Step):
    _carried: dict | None = None
    """Event-driven RFID home screen.

    Uses nfcpy supervision mode so the PN532 fires on_place/on_remove natively —
    no application-level polling for tag presence. The step runs until the user
    navigates away (cancel).

    Behaviour:
      tag placed (new)  → start_playback for that album
      tag still present → no-op (PN532 supervises; on_place is not re-fired)
      tag removed       → pause, whatever is playing (Autoplay after the album too)
    """

    def __init__(self) -> None:
        super().__init__()
        self._cancel = threading.Event()
        self._sim_tag: str | None = None
        self.artist: str = ""
        self.shuffle_active: bool = False
        self.screen_off: bool = False
        self.tag_active: bool = False        # a tag is on the reader (the box is in use)
        self.tag_uri: str | None = None
        self._idle_since: float = time.monotonic()
        self._shuffle_set_at: float = 0.0
        self.repeat_state: str = "off"       # "off", "context" or "track"
        self._repeat_set_at: float = 0.0
        # Where the track was at the last poll (seeking starts from here).
        self.is_playing: bool = False
        self.progress_ms: int = 0
        self.duration_ms: int = 0
        self.progress_at: float = 0.0
        # For the time and album displays.
        self.track_number: int | None = None
        self.total_tracks: int | None = None
        self.album_name: str = ""
        self.album_uri: str | None = None
        self.album_length_ms: int | None = None
        # Extra polls due (monotonic times), on top of the regular interval.
        self._poll_due: list[float] = []
        self._skipping = False               # a skip is on its way to Spotify
        self.track_uri: str | None = None    # the track at the last poll
        # After a skip: the track skipped away from, and until when a poll
        # still reporting it is taken as Spotify not having caught up.
        self._skipped_from: str | None = None
        self._skipped_until = 0.0

    @classmethod
    def remember(cls, step: "HomeScanStep") -> None:
        """Keep `step`'s screen for the next home screen (leaving for the menu)."""
        cls._carried = {k: getattr(step, k) for k in _CARRY_FIELDS} if step.tag_active else None

    def set_shuffle(self, active: bool) -> None:
        """Show a shuffle state we just set; polls won't override it while Spotify settles."""
        self.shuffle_active = active
        self._shuffle_set_at = time.monotonic()

    def set_repeat(self, state: str) -> None:
        """Show a repeat state we just set; polls won't override it while Spotify settles."""
        self.repeat_state = state
        self._repeat_set_at = time.monotonic()

    def set_position(self, progress_ms: int) -> None:
        """Where we just sought to, until the next poll says otherwise."""
        self.progress_ms = progress_ms
        self.progress_at = time.monotonic()

    def position_ms(self) -> int:
        """The track position now, counting on from the last poll while playing."""
        pos = self.progress_ms
        if self.is_playing:
            pos += int((time.monotonic() - self.progress_at) * 1000)
        return min(pos, self.duration_ms) if self.duration_ms else pos

    def note_skip(self, direction: int) -> None:
        """Show a skip the moment it's pressed: the next (or previous) track
        number, from the start. Polls hold off until it reaches Spotify, then
        poll_soon() brings in the real track."""
        if not self.tag_active:
            return
        self._skipping = True
        restart = direction < 0 and self.position_ms() > _PREV_RESTARTS_AFTER_MS
        if not restart:
            if not self._skipped_from:      # a second press: still skipping from the first
                self._skipped_from = self.track_uri
            self.status = "Next track..." if direction > 0 else "Previous track..."
            self.artist = ""
            n = (self.track_number or 0) + direction
            in_album = (self.tag_uri or "").startswith("spotify:album:") and not self.shuffle_active
            if in_album and self.track_number and n >= 1 and (not self.total_tracks or n <= self.total_tracks):
                self.track_number = n
        self.set_position(0)

    def poll_soon(self) -> None:
        """Ask Spotify what's playing now and a few times over the next
        seconds (after a skip)."""
        now = time.monotonic()
        self._poll_due = [now + d for d in _POLL_AFTER_SKIP_SECS]
        self._skipped_until = now + _POLL_AFTER_SKIP_SECS[-1]
        self._skipping = False

    def cancel(self) -> None:
        self._cancel.set()

    def simulate_scan(self, uri: str) -> None:
        """Inject a virtual tag scan; works in both hardware and fallback modes."""
        self._sim_tag = uri

    def wake(self) -> None:
        """Called by the runner on any button press when screen is blanked."""
        self.screen_off = False
        self._idle_since = time.monotonic()

    # ------------------------------------------------------------------

    def run(self, ctx: TaskContext) -> StepOutcome:
        self._cancel.clear()
        self._sim_tag = None
        self.status = "Place tag..."
        self.artist = ""
        self.shuffle_active = False
        self.screen_off = False
        self.tag_active = False
        self.tag_uri = None
        self._idle_since = time.monotonic()
        carried, HomeScanStep._carried = HomeScanStep._carried, None
        carry_until = 0.0
        if carried:
            for k, v in carried.items():
                setattr(self, k, v)
            carry_until = float("inf")         # the wait starts once the reader is watching

        _active_uri: str | None = None
        last_poll = 0.0
        playlog = PlaybackLog()

        def on_poll() -> None:
            nonlocal last_poll
            # Only poll Spotify while a tag is active — idle screen needs no API calls.
            if _active_uri is None:
                return
            if self._skipping:
                return                         # it would show the track being skipped
            now = time.monotonic()
            due = self._poll_due
            if due and now >= due[0]:
                self._poll_due = [t for t in due if t > now]
            elif now - last_poll < _POLL_INTERVAL_SECS:
                return
            last_poll = now
            try:
                from spotifactory import backend
                info = backend.get_now_playing(include_paused=True)
                if self._skipping:
                    return                     # pressed while we were asking: it's stale
                if self._skipped_from:
                    if (info and info.track_uri == self._skipped_from
                            and time.monotonic() < self._skipped_until):
                        return                 # Spotify hasn't caught up with the skip yet
                    self._skipped_from = None
                if info:
                    self.track_uri = info.track_uri
                    playlog.update(info)
                    self.is_playing = info.is_playing
                    self.duration_ms = info.duration_ms
                    self.set_position(info.progress_ms)
                    # The next track starts before the next regular poll: look then.
                    left = (info.duration_ms - info.progress_ms) / 1000
                    if info.is_playing and info.duration_ms and 0 <= left < _POLL_INTERVAL_SECS:
                        at = time.monotonic() + left + _POLL_AFTER_TRACK_END_SECS
                        if not any(abs(t - at) < 1.0 for t in self._poll_due):
                            self._poll_due = sorted(self._poll_due + [at])
                    if time.monotonic() - self._repeat_set_at >= _SHUFFLE_SETTLE_SECS:
                        self.repeat_state = info.repeat_state
                    self.track_number, self.total_tracks = info.track_number, info.total_tracks
                    self.album_name = info.album_name
                    if info.album_uri != self.album_uri:
                        self.album_uri, self.album_length_ms = info.album_uri, None
                        if info.album_uri:
                            try:
                                self.album_length_ms = backend.album_length_ms(info.album_uri)
                            except Exception as e:
                                print(f"[home] album length: {e}", flush=True)
                else:
                    playlog.nothing()
                    self.is_playing = False
                if info and not info.is_playing:
                    info = None
                if info:
                    self.status = info.track_name
                    self.artist = info.artist_name
                    if time.monotonic() - self._shuffle_set_at >= _SHUFFLE_SETTLE_SECS:
                        self.shuffle_active = info.shuffle_active
                elif _active_uri is None:
                    # Tag was removed between poll scheduling and this call.
                    self.status = "Place tag..."
                    self.artist = ""
                    self.shuffle_active = False
                # else: tag still present but Spotify not reflecting playback yet — keep "Loading..."
            except Exception as e:
                playlog.error(e)

        def on_place(card: dict) -> None:
            nonlocal _active_uri, last_poll, carry_until
            from spotifactory import backend
            uri = backend.pick_uri(card.get("uris") or ([card["uri"]] if card.get("uri") else []))
            if not uri:
                if card.get("uri"):
                    print(f"[home] tag {card['uid']} has no {backend.label()} link: {card.get('uris')}", flush=True)
                    self.status, self.artist = backend.no_link()
                return
            print(f"[home] tag placed {card['uid']} → {uri}", flush=True)
            _active_uri = uri  # set regardless so on_remove can pause if needed
            playlog.reset(uri)
            same = carry_until and uri == self.tag_uri    # back from the menu, same album
            carry_until = 0.0
            self.tag_active = True
            self.tag_uri = uri
            self.screen_off = False
            if not same:
                self.status = "Loading..."
                self.artist = ""
            # Poll as soon as possible — on_poll now guards against resetting "Loading..."
            # to "Place tag..." if Spotify hasn't reflected the new state yet.
            last_poll = time.monotonic() - _POLL_INTERVAL_SECS
            if ctx.dry_run:
                print(f"[home] dry_run: would start_playback {uri}", flush=True)
                return
            result = backend.play_tag(uri)
            if result.message:
                self.status, self.artist = result.message

        def on_remove(card: dict) -> None:
            nonlocal _active_uri
            if not _active_uri:
                if not self.tag_active:       # clear the "no link" message
                    self.status, self.artist = "Place tag...", ""
                return
            if self._cancel.is_set():
                # user navigated away — nfcpy fires on_release as it exits, ignore it
                _active_uri = None
                return
            print(f"[home] tag removed {card['uid']}", flush=True)
            if not ctx.dry_run:
                try:
                    from spotifactory import backend
                    backend.stop_tag()
                except Exception as e:
                    print(f"[home] pause_playback error: {e}", flush=True)
            _active_uri = None
            self.tag_active = False
            self.tag_uri = None
            self.track_uri = self._skipped_from = None
            self.status = "Place tag..."
            self.artist = ""
            self.shuffle_active = False
            self.repeat_state = "off"
            self.is_playing = False
            self._idle_since = time.monotonic()

        def check_idle() -> None:
            if _active_uri is None and not self.screen_off:
                if time.monotonic() - self._idle_since >= _SCREEN_OFF_SECS:
                    self.screen_off = True

        def check_sim() -> None:
            sim = self._sim_tag
            if sim is not None:
                self._sim_tag = None
                on_place({"uid": f"sim:{sim}", "uri": sim})

        def check_carry() -> None:
            nonlocal carry_until
            # The remembered screen, but its tag hasn't turned up: it was lifted
            # while in the menu.
            if carry_until == float("inf"):
                carry_until = time.monotonic() + _CARRY_SECS
            if carry_until and _active_uri is None and time.monotonic() >= carry_until:
                carry_until = 0.0
                self.tag_active, self.tag_uri, self.is_playing = False, None, False
                self.status, self.artist = "Place tag...", ""
                self.shuffle_active, self.repeat_state = False, "off"

        def terminate() -> bool:
            check_sim()
            check_carry()
            on_poll()
            check_idle()
            return self._cancel.is_set()

        # --- attempt real RFID ---
        # watch_tags blocks until terminate() returns True, then nfcpy spends
        # ~1-2s tearing down the ContactlessFrontend. Run it in a daemon thread
        # so we can return Cancel() the instant cancel is set without waiting
        # for hardware teardown to complete.
        try:
            from spotifactory.hardware.rfid import current_port, watch_tags
            print(f"[home] opening RFID reader on {current_port()!r}…", flush=True)

            _rfid_exc: list[Exception] = []
            _rfid_done = threading.Event()

            def _run_rfid() -> None:
                try:
                    while not self._cancel.is_set():
                        watch_tags(on_place=on_place, on_remove=on_remove, terminate=terminate)
                        if not self._cancel.is_set():
                            # nfcpy exited without cancel — PN532 supervision dropped.
                            # Reopen the reader so the home screen keeps working, with
                            # a pause so a reader that keeps failing instantly doesn't
                            # spin reopening the serial port.
                            print("[home] RFID: restarting after unexpected exit", flush=True)
                            self._cancel.wait(1.0)
                except Exception as exc:
                    _rfid_exc.append(exc)
                finally:
                    _rfid_done.set()

            threading.Thread(target=_run_rfid, daemon=True).start()

            while not self._cancel.is_set() and not _rfid_done.is_set():
                self._cancel.wait(timeout=0.05)

            if _rfid_exc:
                raise _rfid_exc[0]  # trigger soft-wait fallback below

        except Exception as exc:
            available = []
            try:
                import glob
                available = (
                    glob.glob("/dev/cu.usbserial*")
                    + glob.glob("/dev/tty.usbserial*")
                    + glob.glob("/dev/ttyUSB*")
                    + glob.glob("/dev/ttyAMA*")
                )
            except Exception:
                pass
            print(
                f"[home] RFID unavailable ({type(exc).__name__}: {exc})\n"
                f"[home]   available: {available or ['(none found)']}\n"
                f"[home]   replug the USB reader — will retry every 30 s",
                flush=True,
            )
            sys.stderr.flush()
            self.status = "Replug RFID reader"
            self.artist = ""

            _next_rfid_retry = time.monotonic() + 30.0

            while not self._cancel.is_set():
                terminate()
                self._cancel.wait(timeout=0.05)

                if time.monotonic() >= _next_rfid_retry and not self._cancel.is_set():
                    _next_rfid_retry = time.monotonic() + 30.0
                    print("[home] retrying RFID connection…", flush=True)
                    try:
                        watch_tags(
                            on_place=on_place, on_remove=on_remove,
                            terminate=terminate,
                        )
                        # watch_tags exited cleanly — terminate() returned True
                        break
                    except Exception:
                        pass  # still not available; keep waiting

        return Cancel()
