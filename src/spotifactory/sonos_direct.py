"""Sonos speakers played directly: the Sonos streams Spotify itself.

A Sonos chosen in Choose Speaker gets the tag's album or playlist queued on
it over the local network (UPnP, through SoCo's ShareLink plugin), in the
form Sonos's own app uses for Spotify. The Sonos then plays it with the
Spotify account linked in the Sonos app; the box only sends commands, so no
audio goes through the box's Wi-Fi. Pause, skip, seek, shuffle, repeat and
volume go to the Sonos the same way, and what's playing is read back from it.

Works on S1 and S2 speakers alike (UPnP is on both), as long as:
- Spotify is added in the Sonos app (Settings > Services & Voice), and
- UPnP hasn't been turned off in the Sonos app (S2 lets owners turn it off).

No Spotify login is needed for any of it, so it works in every Spotify mode.
See docs/sonos.md.
"""
from __future__ import annotations

import html
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from spotifactory.backend.types import NowPlayingInfo, TagPlay

ID_PREFIX = "sonos:"
UID_KEY = "SPOTIFACTORY_SONOS_UID"
NAME_KEY = "SPOTIFACTORY_SONOS_NAME"
IP_KEY = "SPOTIFACTORY_SONOS_IP"       # last known address, to skip discovery

_DISCOVERY_SECS = 3.0


class SonosError(Exception):
    """The chosen Sonos couldn't do what was asked. `hint` is a second line
    for the screen."""

    def __init__(self, message: str, hint: str = "not responding"):
        super().__init__(message)
        self.hint = hint


# --- Choosing ------------------------------------------------------------------

def is_sonos_id(device_id: str | None) -> bool:
    return bool(device_id) and str(device_id).startswith(ID_PREFIX)


def chosen() -> tuple[str, str] | None:
    """(uid, room name) of the Sonos in use, or None."""
    uid = os.environ.get(UID_KEY, "").strip()
    if not uid:
        return None
    return uid, os.environ.get(NAME_KEY, "").strip()


def _discover() -> list:
    import soco.discovery
    found = soco.discovery.discover(timeout=_DISCOVERY_SECS) or set()
    return sorted(found, key=lambda z: z.player_name)


def speakers() -> list[dict]:
    """Sonos rooms on the network, as Choose Speaker rows. Only the rooms the
    Sonos app shows (no surrounds or subs)."""
    current = chosen()
    current_uid = current[0] if current else None
    rows = []
    for zone in _discover():
        try:
            uid, name = zone.uid, zone.player_name
        except Exception as e:
            print(f"[sonos] skipping {getattr(zone, 'ip_address', '?')}: {e}", flush=True)
            continue
        _rooms[uid] = zone
        rows.append({"id": ID_PREFIX + uid, "name": name, "type": "Sonos",
                     "is_active": uid == current_uid, "is_restricted": False,
                     "ip": zone.ip_address})
    return rows


def select(device: dict) -> None:
    """Use the Sonos room `device` (a row from speakers())."""
    from spotifactory.settings import save_setting
    uid = device["id"][len(ID_PREFIX):]
    save_setting(UID_KEY, uid)
    save_setting(NAME_KEY, device.get("name", ""))
    if device.get("ip"):
        save_setting(IP_KEY, device["ip"])
    print(f"[sonos] chose {device.get('name')!r} ({uid})", flush=True)


def release() -> None:
    """Stop using a Sonos (another speaker was chosen)."""
    from spotifactory.settings import save_setting
    if chosen() is None:
        return
    for key in (UID_KEY, NAME_KEY, IP_KEY):
        save_setting(key, "")


# --- Reaching the chosen room ------------------------------------------------------

_rooms: dict = {}          # uid -> soco.SoCo


def _room():
    """The chosen room's SoCo, found at its last address or by discovery."""
    current = chosen()
    if current is None:
        raise SonosError("no Sonos chosen", "Choose Speaker")
    uid, name = current
    zone = _rooms.get(uid)
    if zone is None:
        ip = os.environ.get(IP_KEY, "").strip()
        if ip:
            import soco
            candidate = soco.SoCo(ip)
            try:
                if candidate.uid == uid:
                    zone = candidate
            except Exception as e:
                print(f"[sonos] {name!r} not at {ip}: {e}", flush=True)
    if zone is None:
        for found in _discover():
            try:
                if found.uid == uid:
                    zone = found
                    break
            except Exception:
                continue
        if zone is None:
            raise SonosError(f"{name!r} not found on the network", "not found")
        from spotifactory.settings import save_setting
        save_setting(IP_KEY, zone.ip_address)
    _rooms[uid] = zone
    return zone


def _coordinator():
    """The group coordinator for the chosen room: transport commands go there."""
    for attempt in (1, 2):
        zone = _room()
        try:
            group = zone.group
            return group.coordinator if group and group.coordinator else zone
        except OSError as e:
            # No answer there (requests' errors are OSErrors): the router may
            # have given the speaker a new address, so look for it once more.
            _rooms.clear()
            if attempt == 2:
                raise _explain(e) from e
            print(f"[sonos] no answer at {zone.ip_address}, looking again", flush=True)
        except Exception as e:
            raise _explain(e) from e


def _explain(e: Exception) -> SonosError:
    """A SonosError for a failed UPnP call, with what the owner can do."""
    text = str(e)
    print(f"[sonos] {type(e).__name__}: {text}", flush=True)
    if "403" in text or "Forbidden" in text:
        # S2 speakers refuse UPnP control when it's turned off in the Sonos app.
        return SonosError(text, "turn on UPnP")
    if "800" in text or "402" in text or "Unsupported URI" in text:
        # AddURIToQueue refused: usually Spotify isn't added in the Sonos app.
        return SonosError(text, "add Spotify in Sonos")
    if isinstance(e, SonosError):
        return e
    return SonosError(text)


# --- Playing --------------------------------------------------------------------------

_lock = threading.Lock()
_last_uri: str | None = None          # the album/playlist last queued from a tag
_queue_mark: tuple | None = None      # (size, first item) of the queue that tag made


def _queue_and_play(uri: str) -> None:
    """Replace the Sonos queue with `uri` (spotify:album:…, :playlist:…,
    :track:…) and play it from the top."""
    global _last_uri, _queue_mark
    from soco.plugins.sharelink import ShareLinkPlugin
    coordinator = _coordinator()
    try:
        coordinator.clear_queue()
        ShareLinkPlugin(coordinator).add_share_link_to_queue(uri)
        coordinator.play_from_queue(0)
    except Exception as e:
        raise _explain(e) from e
    _last_uri = uri
    _queue_mark = _mark(coordinator)
    print(f"[sonos] queued {uri} on {coordinator.player_name!r}", flush=True)
    _watch_start(coordinator, uri)


_WATCH_SECS = 60.0
_WATCH_POLL_SECS = 2.0
_watching = 0               # number of the newest watch; older ones give up


def _watch_start(coordinator, uri: str) -> None:
    """Log what the Sonos does in the first minute: an Era 100 once took an
    album, then stopped by itself after 24 s (docs/sonos.md)."""
    global _watching
    _watching += 1
    threading.Thread(target=_watch, args=(coordinator, uri, _watching),
                     daemon=True, name="sonos-watch").start()


def _watch(coordinator, uri: str, number: int) -> None:
    started = time.monotonic()
    last = None
    while number == _watching and time.monotonic() - started < _WATCH_SECS:
        try:
            info = coordinator.get_current_transport_info()
        except Exception as e:
            print(f"[sonos] watch: {type(e).__name__}: {e}", flush=True)
            return
        state = info.get("current_transport_state", "")
        if state != last:
            print(f"[sonos] {time.monotonic() - started:.0f}s: {state} "
                  f"({info.get('current_transport_status', '?')})", flush=True)
            last = state
        if state == "PAUSED_PLAYBACK":
            return                       # paused by someone, nothing to learn
        time.sleep(_WATCH_POLL_SECS)


def _mark(coordinator) -> tuple | None:
    """What the queue looks like now: its size and first item. None if the
    Sonos won't say."""
    try:
        first = coordinator.get_queue(0, 1)
        item = first[0].resources[0].uri if len(first) else None
        return (coordinator.queue_size, item)
    except Exception as e:
        print(f"[sonos] queue: {type(e).__name__}: {e}", flush=True)
        return None


def _still_ours() -> bool:
    """Is the Sonos still on the queue the last tag made? Someone may have
    played something else from the Sonos app while the tag was off; then the
    tag should start its album again, not resume their music (as gukebox does)."""
    coordinator = _coordinator()
    try:
        source = coordinator.get_current_media_info().get("uri", "")
    except Exception as e:
        print(f"[sonos] media info: {type(e).__name__}: {e}", flush=True)
        return False
    if not source.startswith("x-rincon-queue:"):
        return False                     # playing radio, line-in, TV, AirPlay...
    return _queue_mark is not None and _mark(coordinator) == _queue_mark


def _state() -> str:
    """PLAYING, PAUSED_PLAYBACK, STOPPED or TRANSITIONING."""
    try:
        return _coordinator().get_current_transport_info().get("current_transport_state", "")
    except SonosError:
        raise
    except Exception as e:
        raise _explain(e) from e


def _call(method: str, *args) -> None:
    coordinator = _coordinator()
    try:
        getattr(coordinator, method)(*args)
    except Exception as e:
        raise _explain(e) from e


def play_tag(uri: str) -> TagPlay:
    """Start `uri` on the chosen Sonos, or resume it if it's what the last tag
    queued there (lifting the tag only paused it)."""
    name = (chosen() or ("", "Sonos"))[1] or "Sonos"
    with _lock:
        try:
            if uri == _last_uri and _state() == "PAUSED_PLAYBACK" and _still_ours():
                _call("play")
                print(f"[sonos] resumed {uri} on {name!r}", flush=True)
            else:
                _queue_and_play(uri)
            return TagPlay()
        except SonosError as e:
            print(f"[home] Sonos {name!r}: {e}", flush=True)
            return TagPlay((name, e.hint))


def stop_tag() -> None:
    pause()


def start_tag(uri: str) -> None:
    from spotifactory.backend import NoSpeakerError
    with _lock:
        try:
            _queue_and_play(uri)
        except SonosError as e:
            raise NoSpeakerError(str(e)) from e


def play_pause() -> bool | None:
    state = _state()
    if state == "PLAYING":
        _call("pause")
        return False
    try:
        _call("play")
    except SonosError:
        return None             # nothing queued to resume
    return True


def pause() -> None:
    try:
        _call("pause")
    except SonosError as e:
        print(f"[sonos] pause: {e}", flush=True)


def pause_if_local() -> bool:
    """A Sonos isn't the box's own speaker: leave it playing."""
    return False


def resume() -> None:
    _call("play")


def next_track() -> None:
    _call("next")


def prev_track() -> None:
    _call("previous")


def seek(position_ms: int) -> None:
    seconds = max(0, int(position_ms) // 1000)
    _call("seek", f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}")


# Sonos play modes as (shuffle, repeat) and back.
_MODES = {
    "NORMAL": (False, "off"), "REPEAT_ALL": (False, "context"), "REPEAT_ONE": (False, "track"),
    "SHUFFLE_NOREPEAT": (True, "off"), "SHUFFLE": (True, "context"),
    "SHUFFLE_REPEAT_ONE": (True, "track"),
}
_MODE_OF = {v: k for k, v in _MODES.items()}


def _play_mode() -> tuple[bool, str]:
    try:
        return _MODES.get(_coordinator().play_mode, (False, "off"))
    except SonosError:
        raise
    except Exception as e:
        raise _explain(e) from e


def _set_play_mode(shuffle: bool, repeat: str) -> None:
    coordinator = _coordinator()
    try:
        coordinator.play_mode = _MODE_OF[(shuffle, repeat)]
    except Exception as e:
        raise _explain(e) from e


def toggle_shuffle() -> bool | None:
    shuffle, repeat = _play_mode()
    _set_play_mode(not shuffle, repeat)
    return not shuffle


def set_repeat(state: str) -> None:
    shuffle, _ = _play_mode()
    _set_play_mode(shuffle, state if state in ("off", "context", "track") else "off")


def get_volume() -> int | None:
    zone = _room()
    try:
        return int(zone.group.volume if zone.group else zone.volume)
    except Exception as e:
        print(f"[sonos] volume: {_explain(e)}", flush=True)
        return None


def set_volume(percent: int) -> None:
    zone = _room()
    percent = max(0, min(100, int(percent)))
    try:
        if zone.group:
            zone.group.volume = percent
        else:
            zone.volume = percent
    except Exception as e:
        raise _explain(e) from e


# --- What's playing ------------------------------------------------------------------

_TRACK_IN_URI = re.compile(r"spotify:track:([A-Za-z0-9]+)")


def _track_uri(sonos_uri: str) -> str | None:
    """spotify:track:… from the Sonos's own uri for a Spotify track
    (x-sonos-spotify:spotify%3atrack%3a…?sid=…)."""
    m = _TRACK_IN_URI.search(urllib.parse.unquote(sonos_uri or ""))
    return f"spotify:track:{m.group(1)}" if m else None


def _ms(hms: str) -> int:
    try:
        h, m, s = (int(p) for p in (hms or "0:0:0").split(":"))
        return (h * 3600 + m * 60 + s) * 1000
    except ValueError:
        return 0


_META = re.compile(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"')
_track_pages: dict[str, dict] = {}


def _track_page(track_uri: str) -> dict:
    """The album link and cover of a track, from its public open.spotify.com
    page (no login): {"album_uri", "image"}. Remembered per track."""
    if track_uri in _track_pages:
        return _track_pages[track_uri]
    info: dict = {}
    url = "https://open.spotify.com/track/" + track_uri.rsplit(":", 1)[-1]
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            page = resp.read(400_000).decode("utf-8", "replace")
        meta = {k: html.unescape(v) for k, v in _META.findall(page)}
        album = re.search(r"/album/([A-Za-z0-9]+)", meta.get("music:album", ""))
        if album:
            info["album_uri"] = f"spotify:album:{album.group(1)}"
        if meta.get("og:image"):
            info["image"] = meta["og:image"]
    except Exception as e:
        print(f"[sonos] track page for {track_uri}: {e}", flush=True)
        return info                      # not remembered: try again next time
    _track_pages[track_uri] = info
    return info


def get_now_playing(include_paused: bool = False) -> NowPlayingInfo | None:
    try:
        state = _state()
        if state not in ("PLAYING", "TRANSITIONING") and not (include_paused and state == "PAUSED_PLAYBACK"):
            return None
        coordinator = _coordinator()
        track = coordinator.get_current_track_info()
        shuffle, repeat = _play_mode()
    except SonosError as e:
        print(f"[sonos] now playing: {e}", flush=True)
        return None
    except Exception as e:
        print(f"[sonos] now playing: {_explain(e)}", flush=True)
        return None
    if not track.get("title") and not track.get("uri"):
        return None
    track_uri = _track_uri(track.get("uri", ""))
    page = _track_page(track_uri) if track_uri else {}
    playlist = int(track.get("playlist_position") or 0) or None
    return NowPlayingInfo(
        track_name=track.get("title", ""),
        artist_name=track.get("artist", ""),
        album_name=track.get("album", ""),
        album_uri=page.get("album_uri"),
        artwork_url=page.get("image") or track.get("album_art") or None,
        shuffle_active=shuffle,
        context_uri=_last_uri,
        is_playing=state in ("PLAYING", "TRANSITIONING"),
        device_name=(chosen() or ("", ""))[1] or None,
        track_uri=track_uri,
        track_number=playlist,
        progress_ms=_ms(track.get("position", "")),
        duration_ms=_ms(track.get("duration", "")),
        repeat_state=repeat,
    )


def tag_targets() -> list[dict]:
    """Write Tag: what's playing's album, and the playlist a tag queued."""
    info = get_now_playing(include_paused=True)
    targets = []
    if info and info.album_uri:
        targets.append({"uri": info.album_uri, "label": info.album_name or "This album"})
    if _last_uri and _last_uri.startswith("spotify:playlist:"):
        targets.append({"uri": _last_uri, "label": "This playlist"})
    return targets
