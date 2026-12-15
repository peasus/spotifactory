"""Pausing the player when tracks skip in a storm (skip_guard.py)."""
from spotifactory.skip_guard import SkipGuard, current_track


def test_normal_listening_never_trips_it():
    guard = SkipGuard()
    # The same track reported every second for ten minutes, then the next one.
    for t in range(600):
        assert not guard.seen("spotify:track:A", float(t))
    assert not guard.seen("spotify:track:B", 600.0)


def test_quick_manual_skipping_stays_under_the_limit():
    guard = SkipGuard()
    for i in range(5):                       # five skips, three seconds apart
        assert not guard.seen(f"spotify:track:T{i}", i * 3.0)


def test_a_new_track_every_half_second_is_a_storm():
    guard = SkipGuard()
    tripped = [guard.seen(f"spotify:track:T{i}", i * 0.4) for i in range(10)]
    assert tripped.index(True) == 5         # the sixth track in two seconds
    guard.reset()
    assert not guard.seen("spotify:track:T10", 4.4)


def test_old_changes_drop_out_of_the_window():
    guard = SkipGuard(window=15.0, max_tracks=6)
    for i in range(5):
        guard.seen(f"spotify:track:T{i}", float(i))
    assert not guard.seen("spotify:track:T5", 30.0)


def test_nothing_playing_counts_as_no_change():
    guard = SkipGuard()
    for t in range(20):
        assert not guard.seen(None, float(t))


def test_track_is_read_from_any_layout():
    assert current_track('playing spotify:track:5HOSXs3FoCcmLebrX2bpAD "Burst" [0:00 / 6:41]') \
        == "spotify:track:5HOSXs3FoCcmLebrX2bpAD"
    assert current_track('{"track":{"uri":"spotify:track:abc123"}}') == "spotify:track:abc123"
    assert current_track("nothing playing") is None
