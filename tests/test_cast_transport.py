"""Pause and skip on a Cast speaker (cast_transport.py), from the events
`soloist ctl trace` gave on a box (2026-12-15)."""
from spotifactory.cast_transport import RESTART, STOP, Transport, parse


def _track(ms):
    return {"type": "track_changed",
            "item": {"uri": "spotify:track:x", "decorations": {"playback": {"duration_ms": ms}}}}


def _pos(ms, speed=1):
    # As Soloist sends it: the values nested under "position".
    return {"type": "position_sync",
            "position": {"position_ms": ms, "timestamp_ms": 0, "speed": speed}}


def _status(s):
    return {"type": "playback_changed", "status": s}


def _playing(t, now=0.0, duration=224_900):
    t.feed(_track(duration), now)
    t.feed(_status("playing"), now)
    t.feed(_pos(0), now)


def test_parses_a_trace_line():
    assert parse('12:00:01.123 {"type": "playback_changed", "status": "paused"}')["status"] == "paused"
    assert parse("connected") is None


def test_pause_stops_the_speaker_and_play_casts_again():
    t = Transport()
    _playing(t)
    assert t.feed(_status("paused"), 10_000) == STOP
    assert t.feed(_pos(10_000, speed=0), 10_050) is None
    assert t.feed(_status("paused"), 10_100) is None          # once
    assert t.feed(_status("playing"), 20_000) == RESTART
    assert t.feed(_pos(10_000), 20_010) is None               # where it paused: no jump


def test_a_skip_casts_the_new_track():
    t = Transport()
    _playing(t)
    t.feed(_pos(30_000), 30_000)
    assert t.feed(_track(180_000), 31_000) == RESTART


def test_a_track_ending_by_itself_flows_on():
    t = Transport()
    _playing(t, duration=224_900)
    t.feed(_pos(224_500), 224_500)
    assert t.feed(_track(200_000), 224_900) is None
    assert t.feed(_status("buffering"), 224_950) is None
    assert t.feed(_status("playing"), 225_400) is None
    assert t.feed(_pos(0), 225_400) is None


def test_previous_restarting_the_track_and_seeks_cast_again():
    t = Transport()
    _playing(t)
    t.feed(_pos(15_000), 15_000)
    t.feed(_status("buffering"), 15_100)
    assert t.feed(_pos(0, speed=0), 15_100) == RESTART         # "previous" 15 s in
    t.feed(_status("playing"), 15_300)
    assert t.feed(_pos(200_000), 20_000) == RESTART            # seek near the end


def test_skips_while_paused_wait_for_play():
    t = Transport()
    _playing(t)
    assert t.feed(_status("paused"), 5_000) == STOP
    assert t.feed(_track(100_000), 6_000) is None
    assert t.feed(_status("playing"), 7_000) == RESTART


def test_regular_position_updates_change_nothing():
    t = Transport()
    _playing(t)
    for s in range(1, 60, 3):
        assert t.feed(_pos(s * 1000), s * 1000 + 40) is None


def test_a_flat_position_is_read_too():
    t = Transport()
    _playing(t)
    flat = {"type": "position_sync", "position_ms": 90_000, "speed": 1}
    assert t.feed(flat, 10_000) == RESTART


def test_track_already_playing_when_watching_starts_ends_by_itself():
    t = Transport()
    t.feed({"type": "playback_state", "status": "playing",
            "item": {"decorations": {"playback": {"duration_ms": 200_000}}}}, 0)
    t.feed(_pos(150_000), 0)
    assert t.feed(_pos(199_500), 49_500) is None
    assert t.feed(_track(180_000), 50_000) is None


def test_without_knowing_the_old_track_a_change_is_taken_as_its_end():
    t = Transport()
    assert t.feed(_track(180_000), 0) is None


def test_a_seek_while_paused_waits_for_play():
    t = Transport()
    _playing(t)
    assert t.feed(_status("paused"), 5_000) == STOP
    assert t.feed(_pos(100_000, speed=0), 6_000) is None


def _replay(name):
    """Actions for a `soloist ctl trace` recorded on a box (2026-12-15):
    receive time in seconds, then the event."""
    import pathlib
    t, actions = Transport(), []
    for line in (pathlib.Path(__file__).parent / "data" / name).read_text().splitlines():
        stamp, _, rest = line.partition(" ")
        action = t.feed(parse(rest), float(stamp) * 1000)
        if action:
            actions.append(action)
    return actions


def test_recorded_trace_play_pause_resume_next_previous():
    # a new playlist (from paused), pause, resume, next, previous, pause
    assert _replay("soloist_trace1.events") == [RESTART, STOP, RESTART, RESTART, RESTART, STOP]


def test_recorded_trace_seek_then_track_ends_by_itself():
    # play, seek to 8 s before the end, the track ends into the next, pause
    assert _replay("soloist_trace2.events") == [RESTART, STOP]
