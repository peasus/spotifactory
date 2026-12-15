"""Sonos played directly (spotifactory/sonos_direct.py), with a fake SoCo."""
from __future__ import annotations

import pytest

ALBUM = "spotify:album:6wiUBliPe76YAVpNEdidpY"
KEYS = ("SPOTIFACTORY_SONOS_UID", "SPOTIFACTORY_SONOS_NAME", "SPOTIFACTORY_SONOS_IP",
        "SPOTIFACTORY_DEVICE_ID", "SPOTIFACTORY_DEVICE_NAME", "SPOTIFACTORY_DEVICE_RESTRICTED",
        "SPOTIFACTORY_NETWORK_SPEAKER_ID", "SPOTIFACTORY_NETWORK_SPEAKER_NAME", "MUSIC_BACKEND")


class FakeGroup:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.volume = 30


class FakeZone:
    def __init__(self, name="Living Room", uid="RINCON_1", ip="10.0.0.5"):
        self.player_name, self.uid, self.ip_address = name, uid, ip
        self.group = FakeGroup(self)
        self.calls: list = []
        self.state = "STOPPED"
        self.play_mode = "NORMAL"
        self.fail_with: Exception | None = None
        self.queue: list = []
        self.source = "x-rincon-queue:RINCON_1#0"
        self.track = {
            "title": "Track", "artist": "Artist", "album": "Album",
            "album_art": "http://10.0.0.5:1400/getaa?u=x", "position": "0:01:05",
            "duration": "0:03:20", "playlist_position": "2",
            "uri": "x-sonos-spotify:spotify%3atrack%3aTRACK1?sid=12&flags=8224&sn=2",
        }

    def _do(self, name, *args):
        if self.fail_with:
            raise self.fail_with
        self.calls.append((name,) + args)

    def clear_queue(self): self._do("clear_queue"); self.queue = []
    def play_from_queue(self, i): self._do("play_from_queue", i); self.state = "PLAYING"
    def play(self): self._do("play"); self.state = "PLAYING"
    def pause(self): self._do("pause"); self.state = "PAUSED_PLAYBACK"
    def next(self): self._do("next")
    def previous(self): self._do("previous")
    def seek(self, t): self._do("seek", t)

    def get_current_transport_info(self):
        if self.fail_with:
            raise self.fail_with
        return {"current_transport_state": self.state}

    def get_current_track_info(self):
        return dict(self.track)

    def get_current_media_info(self):
        return {"uri": self.source}

    @property
    def queue_size(self):
        return len(self.queue)

    def get_queue(self, start, count):
        return [FakeItem(u) for u in self.queue[start:start + count]]


class FakeItem:
    def __init__(self, uri):
        self.resources = [type("Res", (), {"uri": uri})()]


class FakeShareLink:
    queued: list = []

    def __init__(self, zone):
        self.zone = zone

    def add_share_link_to_queue(self, uri, **kw):
        if self.zone.fail_with:
            raise self.zone.fail_with
        FakeShareLink.queued.append(uri)
        self.zone.queue += [f"x-sonos-spotify:{uri}:{i}" for i in range(10)]
        return 1


@pytest.fixture
def zone(monkeypatch, tmp_path):
    for key in KEYS:                 # set first, so they're put back afterwards
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    monkeypatch.setattr("spotifactory.settings.env_path", lambda: str(tmp_path / ".env"))
    from spotifactory import sonos_direct
    z = FakeZone()
    monkeypatch.setattr(sonos_direct, "_discover", lambda: [z])
    monkeypatch.setattr(sonos_direct, "_rooms", {})
    monkeypatch.setattr(sonos_direct, "_last_uri", None)
    monkeypatch.setattr(sonos_direct, "_track_pages", {})
    monkeypatch.setattr(sonos_direct, "_track_page",
                        lambda uri: {"album_uri": "spotify:album:ALB", "image": "https://i.scdn.co/image/x"})
    monkeypatch.setattr("soco.plugins.sharelink.ShareLinkPlugin", FakeShareLink)
    FakeShareLink.queued = []
    return z


def _choose(z):
    from spotifactory import backend
    rows = [r for r in backend.list_speakers() if r["id"].startswith("sonos:")]
    backend.choose_speaker(rows[0])
    return rows[0]


@pytest.fixture
def no_spotify(monkeypatch):
    """The backend's own speakers and moves, stubbed: no Web API here."""
    monkeypatch.setattr("spotifactory.spotify.list_speakers", lambda: [
        {"id": "abc", "name": "Living Room", "is_restricted": True, "is_active": True},
        {"id": "airplay:9", "name": "Living Room", "is_active": False},
        {"id": "echo", "name": "Kitchen Echo", "is_active": False},
    ])
    monkeypatch.setattr("spotifactory.spotify.pause_if_local", lambda: False)
    chosen = []
    monkeypatch.setattr("spotifactory.spotify.choose_speaker", lambda d: chosen.append(d))
    return chosen


def test_rooms_replace_their_airplay_and_spotify_entries(zone, no_spotify):
    from spotifactory import backend
    rows = backend.list_speakers()
    names = [(r["id"], r["name"]) for r in rows]
    assert ("echo", "Kitchen Echo") in names
    assert ("sonos:RINCON_1", "Living Room") in names
    assert ("abc", "Living Room") not in names and ("airplay:9", "Living Room") not in names


def test_choosing_a_room_saves_it_and_clears_other_choices(zone, no_spotify, monkeypatch):
    import os
    monkeypatch.setenv("SPOTIFACTORY_DEVICE_ID", "echo")
    _choose(zone)
    assert os.environ["SPOTIFACTORY_SONOS_UID"] == "RINCON_1"
    assert os.environ["SPOTIFACTORY_SONOS_IP"] == "10.0.0.5"
    assert os.environ.get("SPOTIFACTORY_DEVICE_ID", "") == ""
    assert no_spotify == []          # the backend's choose_speaker wasn't used


def test_choosing_another_speaker_releases_the_sonos(zone, no_spotify):
    import os
    from spotifactory import backend
    _choose(zone)
    backend.choose_speaker({"id": "echo", "name": "Kitchen Echo"})
    assert os.environ.get("SPOTIFACTORY_SONOS_UID", "") == ""
    assert no_spotify[-1]["id"] == "echo"


def test_tag_queues_the_album_on_the_sonos(zone, no_spotify):
    from spotifactory import backend
    _choose(zone)
    assert backend.play_tag(ALBUM).message is None
    assert FakeShareLink.queued == [ALBUM]
    assert zone.calls == [("clear_queue",), ("play_from_queue", 0)]


def test_same_tag_again_resumes_instead_of_restarting(zone, no_spotify):
    from spotifactory import backend
    _choose(zone)
    backend.play_tag(ALBUM)
    backend.stop_tag()
    zone.calls.clear()
    backend.play_tag(ALBUM)
    assert zone.calls == [("play",)]
    assert FakeShareLink.queued == [ALBUM]


def test_buttons_go_to_the_sonos(zone, no_spotify):
    from spotifactory import backend
    _choose(zone)
    backend.play_tag(ALBUM)
    zone.calls.clear()
    assert backend.play_pause() is False
    assert backend.play_pause() is True
    backend.next_track()
    backend.prev_track()
    backend.seek(65_000)
    assert zone.calls == [("pause",), ("play",), ("next",), ("previous",), ("seek", "0:01:05")]
    backend.set_volume(45)
    assert zone.group.volume == 45 and backend.get_volume() == 45
    assert backend.toggle_shuffle() is True and zone.play_mode == "SHUFFLE_NOREPEAT"
    backend.set_repeat("context")
    assert zone.play_mode == "SHUFFLE"


def test_now_playing_comes_from_the_sonos(zone, no_spotify):
    from spotifactory import backend
    _choose(zone)
    backend.play_tag(ALBUM)
    info = backend.get_now_playing()
    assert (info.track_name, info.artist_name, info.album_name) == ("Track", "Artist", "Album")
    assert info.track_uri == "spotify:track:TRACK1"
    assert info.album_uri == "spotify:album:ALB"
    assert info.artwork_url == "https://i.scdn.co/image/x"
    assert (info.progress_ms, info.duration_ms) == (65_000, 200_000)
    assert info.context_uri == ALBUM and info.device_name == "Living Room"


@pytest.mark.parametrize("error,hint", [
    (Exception("HTTP 403 Forbidden"), "turn on UPnP"),
    (Exception("UPnP Error 800 received"), "add Spotify in Sonos"),
    (Exception("timed out"), "not responding"),
])
def test_failures_say_what_to_do(zone, no_spotify, error, hint):
    from spotifactory import backend
    _choose(zone)
    zone.fail_with = error
    assert backend.play_tag(ALBUM).message == ("Living Room", hint)


def test_a_room_that_moved_is_found_again(zone, no_spotify, monkeypatch):
    import os
    from spotifactory import backend, sonos_direct
    _choose(zone)
    monkeypatch.setattr(sonos_direct, "_rooms", {})
    monkeypatch.setenv("SPOTIFACTORY_SONOS_IP", "")
    zone.ip_address = "10.0.0.9"
    assert backend.play_tag(ALBUM).message is None
    assert os.environ["SPOTIFACTORY_SONOS_IP"] == "10.0.0.9"


def test_music_assistant_mode_leaves_sonos_alone(zone, monkeypatch):
    from spotifactory import backend, music_assistant
    monkeypatch.setenv("MUSIC_BACKEND", "music_assistant")
    monkeypatch.setenv("SPOTIFACTORY_SONOS_UID", "RINCON_1")
    monkeypatch.setattr(music_assistant, "list_speakers", lambda: [{"id": "ma1", "name": "Den"}])
    assert backend.player() is music_assistant
    assert [r["id"] for r in backend.list_speakers()] == ["ma1"]


def test_track_uri_from_the_sonos_uri():
    from spotifactory.sonos_direct import _track_uri
    assert _track_uri("x-sonos-spotify:spotify%3atrack%3a7azylXFRsebfrIoAtwfjaB?sid=12") == \
        "spotify:track:7azylXFRsebfrIoAtwfjaB"
    assert _track_uri("x-rincon-mp3radio://x") is None


def test_a_speaker_with_a_new_address_is_found_again(zone, monkeypatch):
    from spotifactory import sonos_direct

    class Gone:
        ip_address = "10.0.0.99"

        @property
        def group(self):
            raise ConnectionError("no route to host")

    monkeypatch.setenv(sonos_direct.UID_KEY, zone.uid)
    monkeypatch.setenv(sonos_direct.NAME_KEY, zone.player_name)
    monkeypatch.setattr(sonos_direct, "_rooms", {zone.uid: Gone()})
    monkeypatch.setattr(sonos_direct, "_discover", lambda: [zone])
    assert sonos_direct._coordinator() is zone


def test_the_first_minute_is_logged(zone, monkeypatch, capsys):
    from spotifactory import sonos_direct
    states = iter(["TRANSITIONING", "PLAYING", "STOPPED", "PAUSED_PLAYBACK"])
    monkeypatch.setattr(zone, "get_current_transport_info", lambda: {
        "current_transport_state": next(states), "current_transport_status": "OK"})
    monkeypatch.setattr(sonos_direct, "_WATCH_POLL_SECS", 0)
    monkeypatch.setattr(sonos_direct, "_watching", 7)
    sonos_direct._watch(zone, ALBUM, 7)
    out = capsys.readouterr().out
    assert "TRANSITIONING (OK)" in out and "STOPPED (OK)" in out


def test_tag_restarts_its_album_after_the_sonos_app_played_something_else(zone, no_spotify):
    """Like gukebox: music started from the Sonos app while the tag was off
    must not be resumed by putting the tag back."""
    from spotifactory import backend
    _choose(zone)
    backend.play_tag(ALBUM)
    backend.stop_tag()
    zone.queue = ["x-sonos-spotify:spotify:track:OTHER"]   # Sonos app replaced the queue
    zone.state = "PAUSED_PLAYBACK"
    zone.calls.clear()
    backend.play_tag(ALBUM)
    assert zone.calls == [("clear_queue",), ("play_from_queue", 0)]


def test_tag_restarts_its_album_after_radio_or_tv(zone, no_spotify):
    from spotifactory import backend
    _choose(zone)
    backend.play_tag(ALBUM)
    backend.stop_tag()
    zone.source = "x-sonos-htastream:RINCON_1:spdif"
    zone.calls.clear()
    backend.play_tag(ALBUM)
    assert zone.calls == [("clear_queue",), ("play_from_queue", 0)]
