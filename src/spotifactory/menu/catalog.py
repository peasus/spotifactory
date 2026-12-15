from spotifactory.menu.definitions import ItemDef, MenuDef
from spotifactory.tasks.bluetooth import BluetoothTask
from spotifactory.tasks.capture import CapturePlaylistTask, CaptureTask, WriteTagTask
from spotifactory.tasks.film import FilmCountTask
from spotifactory.tasks.music_source import (
    MusicAssistantServerTask,
    UseMusicAssistantTask,
    UseSpotifyTask,
)
from spotifactory.tasks.reauth import ReAuthTask
from spotifactory.tasks.speaker import SpeakerTask
from spotifactory.tasks.speaker_types import SpeakerTypesTask
from spotifactory.tasks.wifi_setup import WifiSetupTask


def _music_source_shown() -> bool:
    """Gift boxes run Spotify Simple and never need another music source, so
    the menu stays out of their way. A box set to another source, or one with
    SPOTIFACTORY_ADVANCED=1 in .env, shows it."""
    import os

    from spotifactory import backend
    if not backend.is_simple():
        return True
    return os.environ.get("SPOTIFACTORY_ADVANCED", "").strip().lower() in ("1", "true", "yes")


MENUS: dict[str, MenuDef] = {
    "main": MenuDef("Main Menu", [
        ItemDef("Print Album",    task=CaptureTask),
        ItemDef("Print Playlist", task=CapturePlaylistTask, backend=("spotify", "soloist")),
        ItemDef("Film Left",      task=FilmCountTask),
        ItemDef("Choose Speaker", task=SpeakerTask),
        # Which kinds Choose Speaker lists; Music Assistant brings its own.
        ItemDef("Speaker Types",  task=SpeakerTypesTask, backend=("spotify", "soloist")),
        ItemDef("Bluetooth",      task=BluetoothTask),
        ItemDef("Connect Spotify", task=ReAuthTask, backend="spotify"),
        # Simple mode: the speaker key and "pick Spotifactory" again.
        ItemDef("Set Up Speaker", task=ReAuthTask, backend="soloist"),
        ItemDef("Music Source",   submenu="music_source", when=_music_source_shown),
        ItemDef("Scan Tag",       action="home"),
        ItemDef("Check for Updates", action="update"),
        ItemDef("WiFi Setup",     task=WifiSetupTask),
        ItemDef("Write Tag",      task=WriteTagTask),     # fixing a tag: rarely needed
        ItemDef("Reboot",         submenu="confirm_reboot"),
        ItemDef("Shutdown",       submenu="confirm_shutdown"),
    ]),
    # Spotify (with Spotify Connect speakers or not: Speaker Types) or the
    # owner's own Music Assistant server (advanced).
    "music_source": MenuDef("Music Source", [
        ItemDef("Spotify",          task=UseSpotifyTask),
        ItemDef("Music Assistant",  task=UseMusicAssistantTask),
        ItemDef("Change MA Server", task=MusicAssistantServerTask, backend="music_assistant"),
        ItemDef("Back",             action="back"),
    ]),
    # Cancel is listed first so it's the default selection.
    "confirm_reboot": MenuDef("Reboot?", [
        ItemDef("Cancel",     action="back"),
        ItemDef("Reboot now", action="reboot"),
    ], visible_rows=2),
    "confirm_shutdown": MenuDef("Shut down?", [
        ItemDef("Cancel",        action="back"),
        ItemDef("Shut down now", action="shutdown"),
    ], visible_rows=2, subtitle="Unplug to restart"),
}
