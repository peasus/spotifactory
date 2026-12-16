"""Menu > Settings > Speaker Types (speaker_types.py, tasks/speaker_types)."""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest

CAST_ID = "cast:192.168.86.40:8009:5b2e"
AIRPLAY_ID = "owntone:222"


@pytest.fixture
def env(monkeypatch, tmp_path):
    """A box on Spotify Simple listing Bluetooth only, settings in a scratch .env."""
    for key in ("SPOTIFACTORY_SPEAKER_TYPES", "SPOTIFACTORY_SONOS_TYPE_CHOSEN",
                "SPOTIFACTORY_NETWORK_SPEAKERS", "SPOTIFACTORY_NETWORK_SPEAKER_ID",
                "SPOTIFACTORY_NETWORK_SPEAKER_NAME", "SPOTIFACTORY_NETWORK_SPEAKER_KIND",
                "SPOTIFACTORY_SONOS_UID", "SPOTIFACTORY_SONOS_NAME", "SPOTIFACTORY_SONOS_IP",
                "SPOTIFACTORY_DEVICE_ID", "SPOTIFACTORY_DEVICE_NAME",
                "SPOTIFACTORY_DEVICE_RESTRICTED"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MUSIC_BACKEND", "soloist")
    monkeypatch.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth")
    env_file = tmp_path / ".env"
    env_file.write_text("")
    monkeypatch.setattr("spotifactory.settings.env_path", lambda: str(env_file))
    monkeypatch.setattr("spotifactory.services.apply", lambda name: None)
    monkeypatch.setattr("spotifactory.cast_volume.follow", lambda *a, **k: None)
    monkeypatch.setattr("spotifactory.cast_volume.stop", lambda: None)
    return monkeypatch


# --- Which types are on ----------------------------------------------------------

def test_older_boxes_keep_what_they_listed(env):
    from spotifactory import speaker_types as st
    env.delenv("SPOTIFACTORY_SPEAKER_TYPES")
    env.setenv("MUSIC_BACKEND", "spotify")
    assert st.enabled() == {st.BLUETOOTH, st.SONOS, st.CONNECT}
    env.setenv("MUSIC_BACKEND", "soloist")
    assert st.enabled() == {st.BLUETOOTH, st.SONOS}
    env.setenv("SPOTIFACTORY_NETWORK_SPEAKERS", "1")
    assert st.enabled() == {st.BLUETOOTH, st.SONOS, st.AIRPLAY, st.CAST}
    env.delenv("MUSIC_BACKEND")                   # no line: Spotify, as before
    assert st.CONNECT in st.enabled()


def test_spotify_connect_follows_the_backend(env):
    from spotifactory import speaker_types as st
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,connect")
    assert st.CONNECT not in st.enabled()          # MUSIC_BACKEND=soloist wins
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth")
    env.setenv("MUSIC_BACKEND", "spotify")
    assert st.CONNECT in st.enabled()
    env.setenv("MUSIC_BACKEND", "music_assistant")  # remembered for coming back
    assert st.spotify_backend() == "soloist"


def test_new_boxes_list_bluetooth_only():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ("deploy/env.example", "deploy/provision.env.example"):
        lines = (root / name).read_text().splitlines()
        assert "SPOTIFACTORY_SPEAKER_TYPES=bluetooth" in lines, name


# --- Choose Speaker -------------------------------------------------------------

def test_cast_and_airplay_follow_their_own_switch(env):
    from spotifactory import cast_direct, network_speakers, owntone
    airplay = {"id": AIRPLAY_ID, "name": "Living Room", "type": "AirPlay",
               "is_active": False, "is_restricted": False}
    owntone_cast = {"id": "owntone:111", "name": "Kitchen", "type": "Cast",
                    "is_active": False, "is_restricted": False}
    with patch.object(owntone, "speakers", return_value=[owntone_cast, airplay]), \
         patch.object(cast_direct, "available", return_value=True), \
         patch.object(cast_direct, "speakers") as cast:
        assert network_speakers.speakers() == []              # both off
        env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,airplay")
        assert network_speakers.speakers() == [airplay]
        cast.assert_not_called()


def test_a_chosen_cast_speaker_is_let_go_when_cast_is_off(env):
    from spotifactory import network_speakers
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,airplay")
    env.setenv("SPOTIFACTORY_NETWORK_SPEAKER_ID", CAST_ID)
    env.setenv("SPOTIFACTORY_NETWORK_SPEAKER_NAME", "Ceiling")
    assert network_speakers.chosen() is None
    with patch("spotifactory.audio_route.local_sink", return_value=None), \
         patch("spotifactory.cast_direct.stop") as stop:
        network_speakers.forget_if_disabled()
    stop.assert_called_once_with(CAST_ID)
    assert os.environ["SPOTIFACTORY_NETWORK_SPEAKER_ID"] == ""


def test_choosing_saves_the_speakers_kind(env):
    from spotifactory import network_speakers
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,cast")
    with patch("spotifactory.owntone.select"):
        with pytest.raises(network_speakers.NetworkSpeakerError):
            network_speakers.select({"id": AIRPLAY_ID, "name": "Living Room", "type": "AirPlay"})
    with patch("spotifactory.owntone.select"), patch("spotifactory.owntone.stop"):
        network_speakers.select({"id": "owntone:111", "name": "Kitchen", "type": "Cast"})
    assert os.environ["SPOTIFACTORY_NETWORK_SPEAKER_KIND"] == "cast"
    assert network_speakers.chosen() == ("owntone:111", "Kitchen")


def _box_and_sonos(env, rooms):
    from spotifactory import backend, sonos_direct
    with patch.object(sonos_direct, "speakers", return_value=rooms) as find, \
         patch("spotifactory.network_speakers.speakers", return_value=[]):
        return backend.list_speakers(), find


ROOM = {"id": "sonos:RINCON_1", "name": "Kitchen", "type": "Sonos",
        "is_active": False, "is_restricted": False}


def test_bluetooth_off_hides_the_box(env):
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "sonos")
    rows, _ = _box_and_sonos(env, [ROOM])
    assert [r["name"] for r in rows] == ["Kitchen"]
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,sonos")
    rows, _ = _box_and_sonos(env, [ROOM])
    assert [r["name"] for r in rows] == ["Spotifactory", "Kitchen"]


def test_sonos_turns_itself_on_when_one_is_found(env):
    from spotifactory import speaker_types as st
    rows, _ = _box_and_sonos(env, [])
    assert st.SONOS not in st.enabled()
    rows, _ = _box_and_sonos(env, [ROOM])
    assert "Kitchen" in [r["name"] for r in rows]
    assert st.SONOS in st.enabled()


def test_sonos_turned_off_by_hand_stays_off(env):
    env.setenv("SPOTIFACTORY_SONOS_TYPE_CHOSEN", "1")
    rows, find = _box_and_sonos(env, [ROOM])
    find.assert_not_called()
    assert [r["name"] for r in rows] == ["Spotifactory"]


# --- The menu ------------------------------------------------------------------

def _toggle(kind, **kw):
    from spotifactory.tasks.base import TaskContext
    from spotifactory.tasks.speaker_types.steps import ToggleStep
    ctx = TaskContext(dry_run=False, data={"selected": {"type": kind}})
    with patch("spotifactory.tasks.base.time.sleep"):
        return ToggleStep().run(ctx), ctx


def test_menu_shows_ticks_and_keeps_the_cursor(env):
    from spotifactory.menu.navigation import NavStack
    from spotifactory.menu.definitions import MenuDef
    from spotifactory.tasks.speaker_types.steps import _menu
    menu = _menu(3)
    assert [i.label for i in menu.items] == [
        "[x] Bluetooth", "[ ] Sonos", "[ ] Spotify Connect",
        "[ ] AirPlay (beta)", "[ ] Cast (beta)", "Back"]
    nav = NavStack(MenuDef("Main", []))
    nav.push(menu)
    assert nav.current.selected_item.label == "[ ] AirPlay (beta)"


def test_toggle_turns_a_type_on_and_back_to_the_list(env):
    from spotifactory import speaker_types as st
    from spotifactory.tasks.base import Continue
    outcome, ctx = _toggle(st.CAST)
    assert outcome == Continue("list") and ctx.data["speaker_types_index"] == 4
    assert st.enabled() == {st.BLUETOOTH, st.CAST}


def test_the_last_type_stays_on(env):
    from spotifactory import speaker_types as st
    _toggle(st.BLUETOOTH)
    assert st.enabled() == {st.BLUETOOTH}


def test_sonos_off_lets_the_chosen_room_go(env):
    from spotifactory import speaker_types as st
    env.setenv("SPOTIFACTORY_SPEAKER_TYPES", "bluetooth,sonos")
    env.setenv("SPOTIFACTORY_SONOS_UID", "RINCON_1")
    _toggle(st.SONOS)
    assert os.environ["SPOTIFACTORY_SONOS_UID"] == ""
    assert os.environ["SPOTIFACTORY_SONOS_TYPE_CHOSEN"] == "1"


def test_connect_on_asks_for_the_sign_in_first(env):
    from spotifactory import speaker_types as st
    from spotifactory.tasks.base import Continue
    with patch("spotifactory.spotify.has_login", return_value=False):
        outcome, _ = _toggle(st.CONNECT)
    assert outcome == Continue("qr_auth")
    assert os.environ["MUSIC_BACKEND"] == "soloist"        # not until signed in


def test_connect_on_with_a_login_switches_at_once(env):
    from spotifactory import speaker_types as st
    with patch("spotifactory.spotify.has_login", return_value=True):
        _toggle(st.CONNECT)
    assert os.environ["MUSIC_BACKEND"] == "spotify"
    assert st.enabled() == {st.BLUETOOTH, st.CONNECT}


def test_connect_off_goes_simple_and_drops_a_connect_speaker(env):
    from spotifactory import speaker_types as st
    env.setenv("MUSIC_BACKEND", "spotify")
    env.setenv("SPOTIFACTORY_DEVICE_ID", "echo-1")
    _toggle(st.CONNECT)
    assert os.environ["MUSIC_BACKEND"] == "soloist"
    assert os.environ["SPOTIFACTORY_DEVICE_ID"] == ""


def test_the_connect_sign_in_runs_on_a_simple_box(env):
    from spotifactory.tasks.speaker_types.steps import ConnectQRStep
    assert ConnectQRStep.skip_in_simple is False


def test_speaker_types_is_in_settings_except_with_music_assistant(env):
    from spotifactory.menu.catalog import MENUS
    item = next(i for i in MENUS["settings"].items if i.label == "Speaker Types")
    assert item.shown()
    env.setenv("MUSIC_BACKEND", "music_assistant")
    assert not item.shown()
