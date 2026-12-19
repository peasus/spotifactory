"""Simple mode: the box's own Soloist player, no Spotify login
(soloist_backend.py, spotify_public.py, Menu > Settings > Music Source)."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from spotifactory import soloist_backend as sb
from spotifactory import spotify_public

COVERS = [
    {"url": "https://i.scdn.co/image/ab67616d00004851aa", "size": "small"},
    {"url": "https://i.scdn.co/image/ab67616d00001e02aa", "size": "default"},
    {"url": "https://i.scdn.co/image/ab67616d0000b273aa", "size": "large"},
    {"url": "https://i.scdn.co/image/ab67616d0000b273aa", "size": "xlarge"},
]

ALBUM_STATE = {
    "type": "playback_state", "status": "playing", "is_active": True, "volume": 40,
    "options": {"shuffle": False, "repeat_context": True, "repeat_track": False},
    "position": {"position_ms": 61000, "timestamp_ms": 1},
    "item": {
        "uri": "spotify:track:t1", "entity_type": "track", "name": "The High Road",
        "decorations": {"playback": {"duration_ms": 230000},
                        "visual_identity": {"cover": COVERS}},
        "album": {"uri": "spotify:album:a1", "name": "Broken Bells"},
        "artists": [{"uri": "spotify:artist:r1", "name": "Broken Bells"},
                    {"uri": "spotify:artist:r2", "name": "Danger Mouse"}],
    },
    "context": {"uri": "spotify:album:a1", "name": "Broken Bells", "entity_type": "album"},
}

PLAYLIST_STATE = {
    "type": "playback_state", "status": "playing", "is_active": True,
    "item": {"uri": "spotify:track:t2", "entity_type": "track",
             "name": "All I Want for Christmas Is You",
             "decorations": {"visual_identity": {"cover": COVERS}}},
    "context": {"uri": "spotify:playlist:p1", "name": "Merry Christmas"},
}


class FakeSoloist:
    def __init__(self, state):
        self.state = state
        self.sent = []

    def send(self, command, answer=None, **fields):
        self.sent.append((command, fields))
        return self.state if answer else None

    def commands(self):
        return [c for c, _ in self.sent if c != "get_state"]


@pytest.fixture
def soloist(monkeypatch):
    fake = FakeSoloist(dict(ALBUM_STATE))
    monkeypatch.setattr(sb, "_client", fake)
    monkeypatch.setattr(sb, "_last_tag_uri", None)
    monkeypatch.setattr("spotifactory.player_login.signed_in", lambda: True)
    monkeypatch.setattr("spotifactory.network_speakers.route_audio", lambda: False)
    monkeypatch.setattr("spotifactory.network_speakers.after_play", lambda *a, **k: None)
    monkeypatch.delenv("SPOTIFACTORY_NETWORK_SPEAKER_ID", raising=False)
    return fake


def test_now_playing_for_an_album_comes_from_soloist(soloist):
    with patch.object(spotify_public, "track") as page:
        info = sb.get_now_playing()
    page.assert_not_called()
    assert info.track_name == "The High Road"
    assert info.artist_name == "Broken Bells, Danger Mouse"
    assert (info.album_name, info.album_uri) == ("Broken Bells", "spotify:album:a1")
    assert info.artwork_url.endswith("b273aa")             # the biggest cover
    assert (info.progress_ms, info.duration_ms) == (61000, 230000)
    assert info.repeat_state == "context" and not info.shuffle_active
    assert info.context_uri == "spotify:album:a1"


def test_playlist_track_details_come_from_the_public_page(soloist):
    soloist.state = PLAYLIST_STATE
    page = {"artist": "Mariah Carey", "album_name": "Merry Christmas",
            "album_uri": "spotify:album:m1", "name": "", "image_url": None, "year": "1994"}
    with patch.object(spotify_public, "track", return_value=page) as lookup:
        info = sb.get_now_playing()
    lookup.assert_called_once_with("spotify:track:t2")
    assert info.artist_name == "Mariah Carey"
    assert info.album_uri == "spotify:album:m1"
    assert info.artwork_url.endswith("b273aa")


def test_tag_for_another_album_starts_it(soloist):
    assert sb.play_tag("spotify:album:other").message is None
    assert soloist.sent[-1] == ("play", {"uri": "spotify:album:other"})


def test_tag_for_the_loaded_album_resumes(soloist):
    soloist.state = dict(ALBUM_STATE, status="paused")
    sb.play_tag("spotify:album:a1")
    assert soloist.sent[-1] == ("play", {})


def test_tag_wakes_the_box_when_it_isnt_the_playing_device(soloist):
    soloist.state = dict(ALBUM_STATE, is_active=False)
    sb.play_tag("spotify:playlist:p9")
    assert soloist.commands() == ["activate", "play"]


def test_tag_before_anyone_picked_the_box(soloist, monkeypatch):
    monkeypatch.setattr("spotifactory.player_login.signed_in", lambda: False)
    assert sb.play_tag("spotify:album:a1").message == ("Pick Spotifactory", "in Spotify app")
    assert soloist.sent == []


def test_buttons(soloist):
    sb.next_track(); sb.prev_track(); sb.seek(-5); sb.set_volume(130)
    assert soloist.sent == [("skip_next", {}), ("skip_prev", {}),
                            ("seek", {"position_ms": 0}), ("set_volume", {"volume": 100})]
    assert sb.get_volume() == 40
    assert sb.play_pause() is False and soloist.sent[-1] == ("pause", {})


def test_write_tag_offers_album_and_playlist(soloist):
    soloist.state = PLAYLIST_STATE
    page = {"artist": "Mariah Carey", "album_name": "Merry Christmas",
            "album_uri": "spotify:album:m1", "name": "", "image_url": None, "year": ""}
    with patch.object(spotify_public, "track", return_value=page):
        targets = sb.tag_targets()
    assert targets == [{"uri": "spotify:album:m1", "label": "Merry Christmas"},
                       {"uri": "spotify:playlist:p1", "label": "Playlist: Merry Christmas"}]


def test_print_playlist_takes_the_cover_from_the_public_page(soloist):
    soloist.state = PLAYLIST_STATE
    with patch.object(spotify_public, "oembed",
                      return_value={"title": "Merry Christmas", "image_url": "https://img/mosaic"}):
        pl = sb.playlist_info()
    assert pl == {"name": "Merry Christmas", "uri": "spotify:playlist:p1",
                  "image_url": "https://img/mosaic", "owner": "", "labelled": True}


def test_print_playlist_without_a_public_cover_uses_the_track(soloist):
    soloist.state = PLAYLIST_STATE
    with patch.object(spotify_public, "oembed", side_effect=OSError("offline")):
        pl = sb.playlist_info()
    assert pl["image_url"].endswith("b273aa")


def test_no_playlist_playing(soloist):
    assert sb.playlist_info() is None


def test_choose_speaker_lists_the_box_and_network_speakers(soloist):
    cast = {"id": "cast:1.2.3.4:8009:x", "name": "Ceiling", "type": "Cast",
            "is_active": False, "is_restricted": False}
    with patch("spotifactory.network_speakers.speakers", return_value=[cast]):
        rows = sb.list_speakers()
    assert [r["name"] for r in rows] == ["Spotifactory", "Ceiling"]
    assert rows[0]["is_active"]
    with patch("spotifactory.network_speakers.release") as release:
        sb.choose_speaker(rows[0])
    release.assert_called_once()


# --- Spotify's public pages ----------------------------------------------------

TRACK_PAGE = """<html><head>
<meta property="og:title" content="All I Want for Christmas Is You"/>
<meta property="og:description" content="Mariah Carey · Merry Christmas · Song · 1994"/>
<meta property="og:image" content="https://i.scdn.co/image/ab67616d0000b273mc"/>
<meta name="music:album" content="https://open.spotify.com/album/61ulfFSm"/>
<meta name="music:musician" content="https://open.spotify.com/artist/4iHNK0tO"/>
</head></html>"""


def test_track_page_meta_tags():
    info = spotify_public.track_from_meta(spotify_public.parse_meta(TRACK_PAGE))
    assert info == {"name": "All I Want for Christmas Is You", "artist": "Mariah Carey",
                    "album_name": "Merry Christmas", "album_uri": "spotify:album:61ulfFSm",
                    "image_url": "https://i.scdn.co/image/ab67616d0000b273mc", "year": "1994"}


def test_oembed_is_asked_once_per_link(monkeypatch):
    calls = []

    def get(url):
        calls.append(url)
        return '{"title": "Today\\u2019s Top Hits", "thumbnail_url": "https://img/ttth"}'
    monkeypatch.setattr(spotify_public, "_get", get)
    monkeypatch.setattr(spotify_public, "_oembed_cache", {})
    for _ in range(2):
        info = spotify_public.oembed("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M")
    assert info == {"title": "Today’s Top Hits", "image_url": "https://img/ttth"}
    assert len(calls) == 1
    assert "open.spotify.com%2Fplaylist%2F37i9dQZF1DXcBWIGoYBM5M" in calls[0]


# --- Choosing the mode -------------------------------------------------------------

def test_mode_setting_picks_the_backend(monkeypatch):
    from spotifactory import backend
    monkeypatch.setenv("MUSIC_BACKEND", "soloist")
    assert backend.current() is sb and backend.is_simple() and backend.uses_soloist()
    monkeypatch.setenv("MUSIC_BACKEND", "")
    assert not backend.is_simple() and backend.uses_soloist()


def test_menu_shows_connect_spotify_only_in_full_mode(monkeypatch):
    from spotifactory.menu.catalog import MENUS
    main = {i.label: i for m in ("main", "settings") for i in MENUS[m].items}
    monkeypatch.setenv("MUSIC_BACKEND", "soloist")
    assert not main["Connect Spotify"].shown() and main["Print Playlist"].shown()
    assert [i.label for i in MENUS["music_source"].items][:2] == ["Spotify", "Music Assistant"]
    assert main["Speaker Types"].shown()
    monkeypatch.setenv("MUSIC_BACKEND", "spotify")
    assert main["Connect Spotify"].shown() and main["Print Playlist"].shown()
    monkeypatch.setenv("MUSIC_BACKEND", "music_assistant")
    assert not main["Print Playlist"].shown()


def test_simple_mode_setup_skips_the_spotify_login(monkeypatch):
    from spotifactory.tasks.base import Continue
    from spotifactory.tasks.reauth.steps import QRAuthStep
    monkeypatch.setenv("MUSIC_BACKEND", "soloist")
    monkeypatch.delenv("RELAY_URL", raising=False)       # would be needed for a login
    assert isinstance(QRAuthStep().run(None), Continue)


def test_music_source_spotify_without_connect_goes_back_to_simple(monkeypatch, tmp_path):
    from spotifactory.tasks.base import Continue, Done, TaskContext
    from spotifactory.tasks.music_source.steps import UseSpotifyStep
    env_file = tmp_path / ".env"
    env_file.write_text("MUSIC_BACKEND=music_assistant\n")
    monkeypatch.setenv("MUSIC_BACKEND", "music_assistant")   # save_setting sets it too; undone after
    monkeypatch.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,sonos")
    monkeypatch.setattr("spotifactory.settings.env_path", lambda: str(env_file))
    monkeypatch.setattr("spotifactory.services.apply", lambda name: None)
    ctx = TaskContext(dry_run=False)
    with patch("spotifactory.player_login.needs_setup", return_value="key"):
        assert isinstance(UseSpotifyStep().run(ctx), Continue)      # on to the speaker key
    assert "MUSIC_BACKEND='soloist'" in env_file.read_text()
    with patch("spotifactory.player_login.needs_setup", return_value=None):
        assert isinstance(UseSpotifyStep().run(ctx), Done)


def test_album_tag_starts_its_album_while_a_playlist_plays_one_of_its_tracks(soloist):
    """Joe's box, 2026-12-15: the tag resumed the playlist instead."""
    soloist.state = {**ALBUM_STATE, "context": {"uri": "spotify:playlist:p1"}}
    sb.play_tag("spotify:album:a1")
    assert ("play", {"uri": "spotify:album:a1"}) in soloist.sent


def test_last_tag_carries_on_with_the_autoplay_after_it(soloist):
    sb.play_tag("spotify:album:a1")
    soloist.state = {**PLAYLIST_STATE, "context": {"uri": "spotify:station:album:a1"}}
    soloist.sent.clear()
    sb.play_tag("spotify:album:a1")
    assert ("play", {}) in soloist.sent
    sb.play_tag("spotify:album:other")
    assert ("play", {"uri": "spotify:album:other"}) in soloist.sent


def test_failed_play_is_not_remembered_as_last_tag(soloist, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("soloist gone")
    monkeypatch.setattr(sb, "_command", boom)
    assert sb.play_tag("spotify:album:a1").message == ("Couldn't play", "try again")
    assert sb._last_tag_uri is None


def test_state_is_never_one_behind(monkeypatch):
    """Soloist sends a playback_state on connecting and on changes, unasked;
    those must not be taken for the answer to a later get_state."""
    import json

    class Socket:
        def __init__(self):
            self.status, self.inbox = "paused", []
            self.push()

        def push(self):
            self.inbox.append(json.dumps({"type": "playback_state", "status": self.status}))

        def send(self, text):
            if json.loads(text)["command"] == "get_state":
                self.push()

        def recv(self):
            return self.inbox.pop(0)

    ws = Socket()
    client = sb._Client()
    monkeypatch.setattr(client, "_connect", lambda: setattr(client, "_ws", ws) or ws)
    monkeypatch.setattr(sb, "_waiting", lambda s: bool(s.inbox))
    monkeypatch.setattr(sb, "_client", client)
    assert sb.get_state()["status"] == "paused"
    for status in ("playing", "paused", "idle"):
        ws.status = status
        assert sb.get_state()["status"] == status


def test_a_volume_jump_on_takeover_is_put_back(soloist, monkeypatch):
    """Seen once on a box: taking over raised Soloist from 40 to 100."""
    import threading
    soloist.state["is_active"] = False
    started = []
    monkeypatch.setattr(threading, "Thread",
                        lambda target, **kw: started.append(target) or type("T", (), {"start": lambda self: None})())

    def activate_jumps(command, answer=None, **fields):
        soloist.sent.append((command, fields))
        if command == "activate":
            soloist.state["volume"] = 100
        if command == "set_volume":
            soloist.state["volume"] = fields["volume"]
        return soloist.state if answer else None
    soloist.send = activate_jumps
    monkeypatch.setattr(sb, "_HOLD_POLL_SECS", 0)
    monkeypatch.setattr(sb, "_HOLD_SECS", 0.05)

    sb.play_tag("spotify:album:other")
    assert len(started) == 1
    started[0]()                                   # the background check
    assert ("set_volume", {"volume": 40}) in soloist.sent
    assert soloist.state["volume"] == 40


def test_no_volume_check_when_soloist_is_already_playing(soloist, monkeypatch):
    import threading
    started = []
    monkeypatch.setattr(threading, "Thread",
                        lambda target, **kw: started.append(target) or type("T", (), {"start": lambda self: None})())
    sb.play_tag("spotify:album:other")
    assert started == []


def test_a_lower_volume_is_left_alone(soloist, monkeypatch):
    monkeypatch.setattr(sb, "_HOLD_POLL_SECS", 0)
    soloist.state["volume"] = 20
    import threading
    started = []
    monkeypatch.setattr(threading, "Thread",
                        lambda target, **kw: started.append(target) or type("T", (), {"start": lambda self: None})())
    sb.hold_volume(40, secs=0.02)
    started[0]()
    assert not any(c == "set_volume" for c, _ in soloist.sent)
