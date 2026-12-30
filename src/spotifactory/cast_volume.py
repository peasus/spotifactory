"""One volume for a Cast speaker: the Spotify slider moves the speaker's own.

On the Cast route there are two volumes in a row: Soloist's (the Spotify
slider, the box's volume buttons) turns the audio down before it's sent, and
the Cast speaker's (Google Home) turns it down again. They multiply, so the
music ends up much quieter than either slider says, and quiet audio sent
over the network loses detail. Soloist can't be told to leave its volume
alone yet (spotify/soloist issue #43).

So while a Cast speaker is chosen, the box:
  * follows Soloist's volume (its `volume_changed` events, read from
    `soloist ctl trace`) and sets the Cast speaker's volume to match;
  * undoes Soloist's turn-down before the audio leaves the box: Soloist
    turns down its PipeWire stream (spotify/soloist issue #23), and the
    Network_speaker sink is turned up by the same amount. PipeWire mixes in
    floating point, so nothing is lost, and Soloist, which watches only its
    own stream, keeps the volume the slider shows;
  * starts in step: when the speaker is chosen, Soloist is set to the
    speaker's current volume (the slider jumps to it, the speaker keeps its
    level), and a change made in Google Home moves the Spotify slider too.

Nothing here is needed for the music to play: if any of it fails, the two
volumes simply stack as before.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time

from spotifactory import audio_route, cast_transport

_TOLERANCE = 1                  # percent: changes this small are our own echo
_MAX_BOOST = 10000              # pactl percent the sink may be turned up to
_RETRY_SECS = 5.0
_SETTLE_SECS = 0.3            # Soloist's stream volume lags its event a little

_lock = threading.Lock()
_follower: "_Follower | None" = None


def follow(device_id: str, name: str = "") -> None:
    """Keep the Cast speaker `device_id` in step with Soloist's volume (in the
    background). Calling it again for the same speaker does nothing."""
    global _follower
    with _lock:
        if _follower and _follower.device_id == device_id and _follower.alive():
            return
        if _follower:
            _follower.stop()
        _follower = _Follower(device_id, name)
        _follower.start()


def stop() -> None:
    """Stop following and send the audio at the level Soloist gives it."""
    global _follower
    with _lock:
        if _follower:
            _follower.stop()
            _follower = None
    _set_sink_percent(100)


# --- PipeWire: undo Soloist's turn-down on the Network_speaker sink ------------

_VOLUME_PCT = re.compile(r"/\s*(\d+)%")


def _stream_percent(sink: str) -> int | None:
    """Volume (pactl percent) of what's playing into `sink`, or None."""
    sinks = audio_route.pactl("list", "short", "sinks")
    if sinks is None or sinks.returncode != 0:
        return None
    index = next((line.split()[0] for line in sinks.stdout.splitlines()
                  if len(line.split()) > 1 and line.split()[1] == sink), None)
    if index is None:
        return None
    inputs = audio_route.pactl("list", "sink-inputs")
    if inputs is None or inputs.returncode != 0:
        return None
    for block in inputs.stdout.split("Sink Input #")[1:]:
        fields = dict(line.strip().split(":", 1) for line in block.splitlines() if ":" in line)
        if fields.get("Sink", "").strip() != index:
            continue
        found = _VOLUME_PCT.findall(fields.get("Volume", ""))
        if found:
            return max(int(p) for p in found)
    return None


def boost_for(stream_percent: int) -> int:
    """Sink percent that cancels a stream at `stream_percent`. pactl percents
    are on a cubic scale, so they multiply like the volumes themselves."""
    if stream_percent <= 0:
        return 100                     # silence stays silence
    return min(_MAX_BOOST, round(100 * 100 / stream_percent))


def _set_sink_percent(percent: int) -> None:
    from spotifactory import owntone
    audio_route.pactl("set-sink-volume", owntone.SINK, f"{percent}%")


def level_stream() -> None:
    """Send the audio at full level, whatever Soloist's slider says."""
    from spotifactory import owntone
    stream = _stream_percent(owntone.SINK)
    if stream is not None:
        _set_sink_percent(boost_for(stream))


# --- Soloist -------------------------------------------------------------------

def parse_event(line: str) -> int | None:
    """The volume (0-100) in a `volume_changed` line of `soloist ctl trace`."""
    start = line.find("{")
    if start < 0:
        return None
    try:
        event = json.loads(line[start:])
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("type") != "volume_changed":
        return None
    try:
        return max(0, min(100, int(event["volume"])))
    except (KeyError, TypeError, ValueError):
        return None


def _soloist_cmd(*args: str) -> list[str]:
    from spotifactory import player_login
    return [player_login.SOLOIST, "ctl", "-w", player_login.WS_ADDR, *args]


def _set_soloist_volume(percent: int) -> None:
    try:
        subprocess.run(_soloist_cmd("volume", str(percent)),
                       capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[cast-volume] soloist volume: {e}", flush=True)


# --- The follower ----------------------------------------------------------------

class _Follower:
    def __init__(self, device_id: str, name: str) -> None:
        self.device_id, self.name = device_id, name
        self._stopped = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._cc = None
        self._sent: int | None = None          # last volume we set on the speaker
        self._restart_lock = threading.Lock()
        self._restart_wanted = self._restarting = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="cast-volume")

    def alive(self) -> bool:
        return self._thread.is_alive() and not self._stopped.is_set()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.terminate()
        self._disconnect()

    # The speaker connection is kept open: it also tells us about volume
    # changes made in Google Home.
    def _speaker(self):
        if self._cc is None:
            from spotifactory import cast_direct
            host, port, uuid = cast_direct._resolve(self.device_id, self.name)
            cc = cast_direct._connect(host, port, uuid, self.name)
            cc.register_status_listener(self)
            self._cc = cc
        return self._cc

    def _disconnect(self) -> None:
        cc, self._cc = self._cc, None
        if cc is not None:
            try:
                cc.disconnect(timeout=5)
            except Exception:
                pass

    def new_cast_status(self, status) -> None:
        """pychromecast: the speaker's status changed (e.g. in Google Home)."""
        level = getattr(status, "volume_level", None)
        if level is None or self._stopped.is_set():
            return
        percent = round(level * 100)
        if self._sent is not None and abs(percent - self._sent) <= _TOLERANCE:
            return
        self._sent = percent
        print(f"[cast-volume] {self.name}: speaker set to {percent}%, Spotify follows", flush=True)
        threading.Thread(target=_set_soloist_volume, args=(percent,), daemon=True).start()

    def _to_speaker(self, percent: int) -> None:
        if self._sent is not None and abs(percent - self._sent) <= _TOLERANCE:
            return
        # Noted before it's sent: pychromecast tells new_cast_status about the
        # new volume before set_volume returns, and that echo must look like
        # ours, not a change in Google Home to send back to Soloist.
        before, self._sent = self._sent, percent
        try:
            self._speaker().set_volume(percent / 100)
        except Exception as e:
            self._sent = before
            print(f"[cast-volume] {self.name}: {e}", flush=True)
            self._disconnect()

    def _start_in_step(self) -> None:
        """Spotify's slider takes the speaker's current volume."""
        try:
            cc = self._speaker()
            level = cc.status.volume_level if cc.status else None
        except Exception as e:
            print(f"[cast-volume] {self.name}: {e}", flush=True)
            self._disconnect()
            return
        if level is not None:
            self._sent = round(level * 100)
            _set_soloist_volume(self._sent)
            time.sleep(_SETTLE_SECS)

    # --- Pause and skip (cast_transport.py) ---------------------------------

    def _transport(self, transport, line: str) -> None:
        event = cast_transport.parse(line)
        if event is None:
            return
        action = transport.feed(event, time.monotonic() * 1000)
        if action == cast_transport.STOP:
            try:
                from spotifactory import cast_direct
                cast_direct.stop_media(self._speaker().media_controller)
                print(f"[cast] {self.name}: paused, speaker stopped", flush=True)
            except Exception as e:
                print(f"[cast] {self.name}: stop: {e}", flush=True)
                self._disconnect()
        elif action == cast_transport.RESTART:
            from spotifactory import cast_buffer, cast_direct
            cast_buffer.reset()                 # the new song's head start starts now
            try:                                # quiet at once, on the open connection
                cast_direct.stop_media(self._speaker().media_controller)
            except Exception as e:
                print(f"[cast] {self.name}: stop: {e}", flush=True)
                self._disconnect()
            self._restart()

    def _restart(self) -> None:
        """Cast the new audio from the start, in the background. Skips that
        come while one is under way are folded into it."""
        with self._restart_lock:
            self._restart_wanted = True
            if self._restarting:
                return
            self._restarting = True

        def run() -> None:
            from spotifactory import cast_direct
            while True:
                with self._restart_lock:
                    if not self._restart_wanted or self._stopped.is_set():
                        self._restarting = False
                        return
                    self._restart_wanted = False
                try:
                    print(f"[cast] {self.name}: new audio, casting it fresh", flush=True)
                    cast_direct.play(self.device_id, self.name, fresh=True)
                except Exception as e:
                    print(f"[cast] {self.name}: {e}", flush=True)
        threading.Thread(target=run, daemon=True, name="cast-restart").start()

    def _run(self) -> None:
        self._start_in_step()
        level_stream()
        while not self._stopped.is_set():
            try:
                self._proc = subprocess.Popen(_soloist_cmd("trace"), stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, text=True)
            except OSError as e:
                print(f"[cast-volume] soloist trace: {e}", flush=True)
                self._stopped.wait(_RETRY_SECS)
                continue
            transport = cast_transport.Transport()
            for line in self._proc.stdout:
                if self._stopped.is_set():
                    break
                self._transport(transport, line)
                percent = parse_event(line)
                if percent is None:
                    continue
                self._to_speaker(percent)
                time.sleep(_SETTLE_SECS)            # Soloist turns its stream down just after
                level_stream()
            if not self._stopped.is_set():
                self._stopped.wait(_RETRY_SECS)     # Soloist restarted: listen again
