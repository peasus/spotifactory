"""Menu > Speaker Types: which kinds of speaker Choose Speaker lists.

    Bluetooth        the box's own player, on its Bluetooth speaker
    Sonos            Sonos rooms, played directly (sonos_direct.py)
    Spotify Connect  Echos, Alexa groups, TVs... through Spotify's Web API.
                     Needs the developer app and the Connect Spotify sign-in,
                     so turning it on shows that sign-in there and then.
    AirPlay (beta)   the box streams to them (network_speakers.py)
    Cast (beta)      the same, for Google Cast speakers and groups

New boxes list Bluetooth only, so a gift box never asks for anything but the
speaker key. Kept in .env as SPOTIFACTORY_SPEAKER_TYPES, e.g.
"bluetooth,sonos". A box set up before this menu existed has no such line and
keeps what it listed before (see _from_older_settings).

Spotify Connect is also the music backend: with it on the box runs
MUSIC_BACKEND=spotify (Web API + Soloist), with it off MUSIC_BACKEND=soloist
(Soloist alone). The list remembers it while the box is on Music Assistant,
whose speakers all come from the Music Assistant server.
"""
from __future__ import annotations

import os

KEY = "SPOTIFACTORY_SPEAKER_TYPES"
# Set once someone turns Sonos on or off in the menu: after that the box no
# longer turns it on by itself when it finds a Sonos.
SONOS_CHOSEN_KEY = "SPOTIFACTORY_SONOS_TYPE_CHOSEN"

BLUETOOTH = "bluetooth"
SONOS = "sonos"
CONNECT = "connect"
AIRPLAY = "airplay"
CAST = "cast"
ALL = (BLUETOOTH, SONOS, CONNECT, AIRPLAY, CAST)

LABELS = {
    BLUETOOTH: "Bluetooth",
    SONOS: "Sonos",
    CONNECT: "Spotify Connect",
    AIRPLAY: "AirPlay (beta)",
    CAST: "Cast (beta)",
}

_LEGACY_NETWORK_KEY = "SPOTIFACTORY_NETWORK_SPEAKERS"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _from_older_settings() -> set[str]:
    """What a box with no SPOTIFACTORY_SPEAKER_TYPES line listed before this
    menu: Bluetooth and Sonos always, Spotify Connect unless it ran Spotify
    Simple, and Cast/AirPlay only with SPOTIFACTORY_NETWORK_SPEAKERS=1."""
    from spotifactory import backend
    types = {BLUETOOTH, SONOS}
    if backend.name() != backend.SOLOIST:
        types.add(CONNECT)
    if _truthy(os.environ.get(_LEGACY_NETWORK_KEY)):
        types |= {AIRPLAY, CAST}
    return types


def _stored() -> set[str] | None:
    raw = os.environ.get(KEY, "").strip()
    if not raw:
        return None
    return {t.strip().lower() for t in raw.split(",") if t.strip().lower() in ALL}


def enabled() -> set[str]:
    """The speaker types turned on now."""
    from spotifactory import backend
    types = _stored()
    if types is None:
        types = _from_older_settings()
    # Spotify Connect follows the backend while on Spotify, so the two can't
    # disagree (e.g. MUSIC_BACKEND set by hand or by a provisioning file).
    if backend.name() == backend.SPOTIFY:
        types = types | {CONNECT}
    elif backend.name() == backend.SOLOIST:
        types = types - {CONNECT}
    return types


def is_on(kind: str) -> bool:
    return kind in enabled()


def save(types: set[str]) -> None:
    from spotifactory.settings import save_setting
    save_setting(KEY, ",".join(t for t in ALL if t in types))


def set_on(kind: str, on: bool) -> None:
    """Turn one type on or off and save the list. Spotify Connect's backend
    switch is done by the caller (tasks/speaker_types), which may need the
    sign-in first."""
    types = enabled()
    types = types | {kind} if on else types - {kind}
    save(types)
    if kind == SONOS:
        from spotifactory.settings import save_setting
        save_setting(SONOS_CHOSEN_KEY, "1")


def spotify_backend() -> str:
    """The backend Music Source > Spotify uses: with Spotify Connect speakers
    or without."""
    from spotifactory import backend
    return backend.SPOTIFY if CONNECT in enabled() else backend.SOLOIST


def sonos_auto_eligible() -> bool:
    """Sonos is off, but nobody chose that: Choose Speaker still looks for
    one and turns Sonos on if it finds a room (it needs no setup)."""
    return not is_on(SONOS) and not _truthy(os.environ.get(SONOS_CHOSEN_KEY))


def auto_enable_sonos() -> None:
    print("[speaker-types] found a Sonos: turning Sonos speakers on", flush=True)
    save(enabled() | {SONOS})
