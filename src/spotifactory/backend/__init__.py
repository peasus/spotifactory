"""The music service the box plays through.

Everything outside the service modules talks to music through here, never to
spotify.py directly, so a box can be switched to another service in one
place (MUSIC_BACKEND in .env, or Menu > Settings > Music Source):

* "spotify" (the default): Spotify's Web API through the owner's developer
  app (Connect Spotify), plus the box's own Soloist player. Plays on Spotify
  Connect speakers too (Echos, Alexa groups, Sonos through Spotify).
* "soloist" (simple mode): the box's Soloist player alone, no developer app
  and no Connect Spotify login (soloist_backend.py). Bluetooth, Cast and
  AirPlay speakers only.
* "music_assistant": the owner's own Music Assistant server (advanced).

Each call looks the backend up when it runs, so tests that patch
``spotifactory.spotify.<name>`` still take effect.
"""
from __future__ import annotations

import os
from types import ModuleType

from spotifactory.backend.types import ChosenDevice, NowPlayingInfo, TagPlay

__all__ = [
    "ChosenDevice", "NowPlayingInfo", "TagPlay",
    "name", "current", "label", "short_label", "no_link", "has_login", "pick_uri",
    "is_music_assistant", "tag_targets",
    "play_tag", "stop_tag", "start_tag",
    "get_now_playing", "play_pause", "pause", "pause_if_local", "resume",
    "next_track", "prev_track", "seek", "toggle_shuffle", "set_repeat",
    "get_volume", "set_volume",
    "list_speakers", "choose_speaker",
    "album_length_ms", "uri_name",
]

BACKEND_KEY = "MUSIC_BACKEND"
_DEFAULT = "spotify"
SPOTIFY = "spotify"
MUSIC_ASSISTANT = "music_assistant"
SOLOIST = "soloist"             # simple mode: no developer app


def name() -> str:
    """The backend chosen for this box ("spotify" unless set otherwise)."""
    return os.environ.get(BACKEND_KEY, "").strip().lower() or _DEFAULT


def is_music_assistant() -> bool:
    return name() == MUSIC_ASSISTANT


def is_simple() -> bool:
    """Simple mode: the box's Soloist player only, no Web API login."""
    return name() == SOLOIST


def uses_soloist() -> bool:
    """The box's own Soloist plays (Spotify and simple modes, not MA)."""
    return name() in (SPOTIFY, SOLOIST)


def current() -> ModuleType:
    chosen = name()
    if chosen == MUSIC_ASSISTANT:
        from spotifactory import music_assistant
        return music_assistant
    if chosen == SOLOIST:
        from spotifactory import soloist_backend
        return soloist_backend
    if chosen != SPOTIFY:
        print(f"[backend] unknown {BACKEND_KEY}={chosen!r}, using Spotify", flush=True)
    from spotifactory import spotify
    return spotify


def player() -> ModuleType:
    """Where playback commands go: a Sonos chosen in Choose Speaker plays
    directly (sonos_direct.py, any Spotify mode), otherwise the backend."""
    if name() != MUSIC_ASSISTANT:
        from spotifactory import sonos_direct
        if sonos_direct.chosen() is not None:
            return sonos_direct
    return current()


def label() -> str:
    """The service's name for screens, e.g. "Checking Spotify..."."""
    return current().LABEL


def short_label() -> str:
    """A short name for tight screens ("Spotify", "MA")."""
    return current().SHORT_LABEL


def no_link() -> tuple[str, str]:
    """Two lines for a tag with nothing this backend can play."""
    return current().NO_LINK


def tag_targets() -> list[dict]:
    """What Write Tag can put on a tag for what's playing: dicts with "uri",
    "label" and optionally "extra" (more links after the first)."""
    return player().tag_targets()


def has_login() -> bool:
    """Whether the backend can be used now (Spotify: a saved login that works)."""
    return current().has_login()


def pick_uri(uris: list[str]) -> str | None:
    """The link on a tag this backend should play, or None if none suits it."""
    return current().pick_uri(uris)


# --- Tags -------------------------------------------------------------------

def play_tag(uri: str) -> TagPlay:
    """Play a tag that was just placed (resume if it's what's already loaded)."""
    return player().play_tag(uri)


def stop_tag() -> None:
    """The tag was lifted: pause wherever play_tag started it."""
    player().stop_tag()


def start_tag(uri: str) -> None:
    """Start `uri` on the usual speaker (a tag placed on the home screen). Raises NoSpeakerError."""
    player().start_tag(uri)


# --- Playback ---------------------------------------------------------------

def get_now_playing(include_paused: bool = False) -> NowPlayingInfo | None:
    return player().get_now_playing(include_paused=include_paused)


def play_pause() -> bool | None:
    return player().play_pause()


def pause() -> None:
    player().pause()


def pause_if_local() -> bool:
    """Pause if it's playing on this box's own speaker; return whether it did."""
    return player().pause_if_local()


def resume() -> None:
    player().resume()


def next_track() -> None:
    player().next_track()


def prev_track() -> None:
    player().prev_track()


def seek(position_ms: int) -> None:
    player().seek(position_ms)


def toggle_shuffle() -> bool | None:
    return player().toggle_shuffle()


def set_repeat(state: str) -> None:
    player().set_repeat(state)


def get_volume() -> int | None:
    return player().get_volume()


def set_volume(percent: int) -> None:
    player().set_volume(percent)


# --- Speakers ---------------------------------------------------------------

def list_speakers() -> list[dict]:
    """Speakers for Choose Speaker: dicts with id, name, is_active, is_restricted.

    Only the types turned on in Menu > Settings > Speaker Types (speaker_types.py).
    Sonos rooms are added in every Spotify mode and played directly
    (sonos_direct.py). Each room's other entries are left out: its AirPlay
    one, and the one Spotify lists while it's playing Spotify (the Web API
    can't start a Sonos)."""
    from spotifactory import speaker_types
    devices = current().list_speakers()
    if name() == MUSIC_ASSISTANT:
        return devices
    if not speaker_types.is_on(speaker_types.BLUETOOTH):
        devices = [d for d in devices if not _is_box_player(d)]
    rooms = _sonos_rooms()
    if not rooms:
        return devices
    from spotifactory import sonos_direct
    room_names = {r["name"].strip().lower() for r in rooms}
    if sonos_direct.chosen() is not None:
        devices = [dict(d, is_active=False) for d in devices]
    kept = [d for d in devices
            if (d.get("name") or "").strip().lower() not in room_names
            or str(d.get("id", "")).startswith(sonos_direct.ID_PREFIX)]
    return kept + rooms


def _is_box_player(device: dict) -> bool:
    """The box's own player (Soloist, on its Bluetooth speaker)."""
    from spotifactory import soloist_backend
    if device.get("id") == soloist_backend.BOX_SPEAKER_ID:
        return True
    return (device.get("name") or "").strip().lower().startswith("spotifactory")


def _sonos_rooms() -> list[dict]:
    """Sonos rooms, if Sonos is on in Speaker Types. Until someone turns
    Sonos on or off there, the box looks anyway and turns it on when it
    finds one, since a Sonos needs no setup."""
    from spotifactory import sonos_direct, speaker_types
    on = speaker_types.is_on(speaker_types.SONOS)
    if not on and not speaker_types.sonos_auto_eligible():
        return []
    try:
        rooms = sonos_direct.speakers()
    except Exception as e:
        print(f"[speaker] Sonos discovery failed: {e}", flush=True)
        return []
    if rooms and not on:
        speaker_types.auto_enable_sonos()
    return rooms


def choose_speaker(device: dict) -> None:
    """Remember `device` as the speaker and move playback there. The choice is
    saved even when the move fails (the exception is raised after saving)."""
    from spotifactory import sonos_direct
    if sonos_direct.is_sonos_id(device.get("id")):
        _choose_sonos(device)
        return
    sonos_direct.release()
    current().choose_speaker(device)


def _choose_sonos(device: dict) -> None:
    """A Sonos room: it plays Spotify itself, so the backend's own choice
    (a Spotify Connect speaker, or Cast/AirPlay through the box) is cleared
    and what's playing on the box is paused."""
    from spotifactory import network_speakers, sonos_direct
    from spotifactory.settings import save_setting
    try:
        current().pause_if_local()
    except Exception as e:
        print(f"[speaker] pausing the box before Sonos: {e}", flush=True)
    network_speakers.release()
    for key in ("SPOTIFACTORY_DEVICE_ID", "SPOTIFACTORY_DEVICE_NAME", "SPOTIFACTORY_DEVICE_RESTRICTED"):
        if os.environ.get(key):
            save_setting(key, "")
    sonos_direct.select(device)


# --- Albums -----------------------------------------------------------------

def album_length_ms(album_uri: str) -> int | None:
    """Total running time of an album, or None if this backend can't tell."""
    return current().album_length_ms(album_uri)


def uri_name(uri: str) -> str:
    """The name of an album or playlist from its link."""
    return current().uri_name(uri)


def playlist_info() -> dict | None:
    """Print Playlist: the playlist playing now, as {"name", "uri",
    "image_url", "owner", "labelled"}, or None if no playlist is playing.
    "labelled" is False for an auto playlist whose name can't be read."""
    return current().playlist_info()


class NoSpeakerError(Exception):
    """There's no speaker to play on (choose one in Choose Speaker)."""
