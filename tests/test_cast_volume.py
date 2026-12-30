"""One volume for Cast speakers (cast_volume.py)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from spotifactory import cast_volume

SINK_INPUTS = """Sink Input #42
\tDriver: PipeWire
\tOwner Module: n/a
\tClient: 7
\tSink: 3
\tSample Specification: float32le 2ch 44100Hz
\tVolume: front-left: 13107 /  20% / -41.94 dB,   front-right: 13107 /  20% / -41.94 dB
\t        balance 0.00
\tProperties:
\t\tapplication.name = "soloist"
Sink Input #43
\tSink: 0
\tVolume: front-left: 65536 / 100% / 0.00 dB,   front-right: 65536 / 100% / 0.00 dB
"""


class Pactl:
    def __init__(self, inputs=SINK_INPUTS):
        self.inputs = inputs
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        out = ""
        if args[:3] == ("list", "short", "sinks"):
            out = "0\tbluez_output.AA.1\tPipeWire\n3\tspotifactory_network\tPipeWire\n"
        elif args[:2] == ("list", "sink-inputs"):
            out = self.inputs
        return MagicMock(returncode=0, stdout=out, stderr="")

    def sink_volume(self):
        return [c[2] for c in self.calls if c[0] == "set-sink-volume"]


def test_reads_volume_events_from_soloist_trace():
    assert cast_volume.parse_event('{"type":"volume_changed","volume":37}') == 37
    assert cast_volume.parse_event('12:00:01 {"type": "volume_changed", "volume": 140}') == 100
    assert cast_volume.parse_event('{"type":"playing"}') is None
    assert cast_volume.parse_event("connected to 127.0.0.1:8765") is None
    assert cast_volume.parse_event('{"type":"volume_changed"}') is None


def test_boost_cancels_the_stream_turn_down():
    assert cast_volume.boost_for(100) == 100
    assert cast_volume.boost_for(20) == 500           # (0.2)^3 * (5)^3 = 1
    assert cast_volume.boost_for(0) == 100            # silence stays silence
    assert cast_volume.boost_for(0.5) == cast_volume._MAX_BOOST


def test_stream_goes_out_at_full_level():
    pactl = Pactl()
    with patch("spotifactory.audio_route.pactl", pactl):
        cast_volume.level_stream()
    # Only the box's stream into the network sink counts (not #43 on the speaker).
    assert pactl.sink_volume() == ["500%"]


def test_no_stream_leaves_the_sink_alone():
    pactl = Pactl(inputs="")
    with patch("spotifactory.audio_route.pactl", pactl):
        cast_volume.level_stream()
    assert pactl.sink_volume() == []


def _follower():
    f = cast_volume._Follower("cast:1.2.3.4:8009:x", "Ceiling")
    cc = MagicMock()
    f._cc = cc
    return f, cc


def test_spotify_volume_moves_the_speaker_once():
    f, cc = _follower()
    f._to_speaker(40)
    f._to_speaker(40)                  # the speaker's own echo of it
    cc.set_volume.assert_called_once_with(0.4)


def test_speakers_echo_of_our_change_isnt_sent_back_to_spotify():
    # pychromecast tells status listeners about the new volume before
    # set_volume returns. Taken for a change in Google Home, that echo sent
    # every Spotify volume straight back to Soloist, and a quick run of them
    # (a slider drag) went round between the two for good, the speaker's
    # volume jumping every half second.
    f, cc = _follower()
    f._sent = 30
    cc.set_volume.side_effect = lambda level: f.new_cast_status(
        SimpleNamespace(volume_level=level))
    with patch.object(cast_volume, "_set_soloist_volume") as soloist:
        for percent in (28, 23, 7, 33, 18):
            f._to_speaker(percent)
        f._stopped.wait(0.2)            # Soloist would be told on its own thread
    soloist.assert_not_called()
    assert [c.args[0] for c in cc.set_volume.call_args_list] == [0.28, 0.23, 0.07, 0.33, 0.18]
    assert f._sent == 18


def test_a_volume_the_speaker_didnt_take_is_sent_again():
    f, cc = _follower()
    f._sent = 30
    cc.set_volume.side_effect = [OSError("speaker went away"), None]
    f._to_speaker(40)
    assert f._sent == 30                # still what the speaker last had
    f._cc = cc                          # connected again
    f._to_speaker(40)
    assert cc.set_volume.call_count == 2
    assert f._sent == 40


def test_google_home_change_moves_the_spotify_slider():
    f, _ = _follower()
    f._sent = 40
    with patch.object(cast_volume, "_set_soloist_volume") as soloist:
        f.new_cast_status(SimpleNamespace(volume_level=0.40))   # our own change
        f.new_cast_status(SimpleNamespace(volume_level=0.65))
        f._stopped.wait(0.2)
    soloist.assert_called_once_with(65)
    assert f._sent == 65


def test_starts_at_the_speakers_volume():
    f, cc = _follower()
    cc.status = SimpleNamespace(volume_level=0.5)
    with patch.object(cast_volume, "_set_soloist_volume") as soloist, \
         patch.object(cast_volume, "_SETTLE_SECS", 0):
        f._start_in_step()
    soloist.assert_called_once_with(50)
    cc.set_volume.assert_not_called()       # the speaker keeps its level


def test_trace_events_drive_speaker_and_level(tmp_path):
    script = tmp_path / "soloist"
    script.write_text('#!/bin/sh\necho \'{"type":"volume_changed","volume":20}\'\nsleep 5\n')
    script.chmod(0o755)
    pactl = Pactl()
    cc = MagicMock()
    cc.status = SimpleNamespace(volume_level=0.3)
    with patch("spotifactory.player_login.SOLOIST", str(script)), \
         patch("spotifactory.audio_route.pactl", pactl), \
         patch.object(cast_volume, "_SETTLE_SECS", 0), \
         patch.object(cast_volume, "_set_soloist_volume") as soloist, \
         patch("spotifactory.cast_direct._resolve", return_value=("1.2.3.4", 8009, "x")), \
         patch("spotifactory.cast_direct._connect", return_value=cc):
        cast_volume.follow("cast:1.2.3.4:8009:x", "Ceiling")
        cast_volume.follow("cast:1.2.3.4:8009:x", "Ceiling")   # already following
        for _ in range(50):
            if cc.set_volume.called:
                break
            cast_volume._follower._stopped.wait(0.05)
        cast_volume.stop()
    soloist.assert_called_once_with(30)                # started at the speaker's level
    cc.set_volume.assert_called_once_with(0.2)
    assert "500%" in pactl.sink_volume()
    assert pactl.sink_volume()[-1] == "100%"          # stop: back to Soloist's level
    assert cast_volume._follower is None
