"""Simple mode: the box's own Soloist player, with no Spotify login.

MUSIC_BACKEND=soloist (Menu > Music Source > Spotify Simple). The box needs
no developer app and no Connect Spotify login, so a new owner only makes a
speaker key in setup and picks Spotifactory in the Spotify app once. Tags,
buttons and the screen all talk to Soloist on the box, over its local
WebSocket (player_login.WS_ADDR, bound to 127.0.0.1).

What's lost against the full Spotify mode: playing on Spotify Connect
speakers (Echos, Alexa groups, Sonos through Spotify, TVs). The box's own
speaker (Bluetooth) and Cast and AirPlay speakers (network_speakers.py) work
as before, since the box plays those itself.

Soloist reports a lot about what's playing (track, covers, album, artists),
but during a playlist it leaves out each track's album and artist and the
playlist's cover; spotify_public.py reads those from Spotify's public pages.

The protocol details (command names, fields) are kept together in the
"Soloist's WebSocket" section below.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from spotifactory.backend.types import NowPlayingInfo, TagPlay

LABEL = "Spotify"
SHORT_LABEL = "Spotify"
NO_LINK = ("No Spotify link", "on this tag")

BOX_SPEAKER_ID = "soloist:box"
_TIMEOUT_SECS = 5.0
_COVER_ORDER = ("xlarge", "large", "default", "small")


class SoloistError(Exception):
    """Soloist isn't running or refused a command."""


# ---------------------------------------------------------------------------
# Soloist's WebSocket
# ---------------------------------------------------------------------------
# Commands are {"type": "command", "command": <name>, ...fields}. Events and
# answers are {"type": <kind>, ...}; get_state is answered with a
# "playback_state" message. Soloist also sends messages nobody asked for: a
# playback_state as soon as you connect, and one for every change.

def _ws_url() -> str:
    from spotifactory import player_login
    return f"ws://{player_login.WS_ADDR}"


def _waiting(ws) -> bool:
    """A message has already arrived on `ws`."""
    import select
    return bool(select.select([ws.sock], [], [], 0)[0])


class _Client:
    """One connection, shared; calls are serialised."""

    def __init__(self) -> None:
        self._ws = None
        self._lock = threading.Lock()

    def _connect(self):
        import websocket   # websocket-client
        try:
            self._ws = websocket.create_connection(_ws_url(), timeout=_TIMEOUT_SECS)
        except Exception as e:
            raise SoloistError(f"Soloist isn't answering: {e}") from e
        return self._ws

    def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _exchange(self, message: dict, answer: str | None) -> dict | None:
        ws = self._ws or self._connect()
        # Throw away what came in since last time. Otherwise an old
        # playback_state is taken for the answer, and every reading after it
        # is one behind (play/pause then does the opposite).
        while _waiting(ws):
            if not ws.recv():
                raise ConnectionError("Soloist closed the connection")
        ws.send(json.dumps(message))
        if answer is None:
            return None
        deadline = time.monotonic() + _TIMEOUT_SECS
        while time.monotonic() < deadline:
            reply = json.loads(ws.recv())
            kind = reply.get("type")
            if kind == answer:
                return reply
            if kind == "error":
                raise SoloistError(f"{message.get('command')}: {reply.get('message') or reply}")
        raise SoloistError(f"{message.get('command')}: no {answer}")

    def send(self, command: str, answer: str | None = None, **fields: Any) -> dict | None:
        """Send a command; with `answer`, wait for that kind of message."""
        message = {"type": "command", "command": command,
                   **{k: v for k, v in fields.items() if v is not None}}
        with self._lock:
            for attempt in (1, 2):
                try:
                    return self._exchange(message, answer)
                except SoloistError:
                    if attempt == 2 or self._ws is not None:
                        raise
                except Exception as e:
                    self.close()             # dropped (Soloist restarted): once more
                    if attempt == 2:
                        raise SoloistError(f"{command}: {e}") from e
        return None


_client = _Client()


def _command(command: str, **fields: Any) -> None:
    _client.send(command, **fields)


def get_state() -> dict:
    """Soloist's playback_state message."""
    return _client.send("get_state", answer="playback_state") or {}


# --- Reading the entities Soloist sends ---------------------------------------
# Every item, context and queue entry has the same envelope: "uri",
# "entity_type", "decorations" (covers under visual_identity.cover, length
# under playback.duration_ms) and, when Soloist has them, a name, its album
# and its artists. Albums and artists are found by their links, wherever they
# sit, so a renamed field doesn't lose them.

def _walk(node: Any, depth: int = 0):
    if depth > 6:
        return
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value, depth + 1)


def _name(entity: dict | None) -> str:
    entity = entity or {}
    for key in ("name", "title"):
        if isinstance(entity.get(key), str) and entity[key]:
            return entity[key]
    for key in ("identity", "metadata"):
        sub = entity.get(key) or (entity.get("decorations") or {}).get(key) or {}
        if isinstance(sub, dict):
            for k in ("name", "title"):
                if isinstance(sub.get(k), str) and sub[k]:
                    return sub[k]
    return ""


def cover_url(entity: dict | None) -> str | None:
    """The biggest cover Soloist gives for an item or context."""
    covers = ((((entity or {}).get("decorations") or {}).get("visual_identity") or {})
              .get("cover") or [])
    by_size = {c.get("size"): c.get("url") for c in covers if isinstance(c, dict) and c.get("url")}
    for size in _COVER_ORDER:
        if by_size.get(size):
            return by_size[size]
    return next(iter(by_size.values()), None)


def _album(item: dict) -> dict:
    for node in _walk({k: v for k, v in item.items() if k != "uri"}):
        if str(node.get("uri", "")).startswith("spotify:album:"):
            return node
    return {}


def _artists(item: dict) -> list[dict]:
    seen, found = set(), []
    for node in _walk({k: v for k, v in item.items() if k != "uri"}):
        uri = str(node.get("uri", ""))
        if uri.startswith("spotify:artist:") and uri not in seen and _name(node):
            seen.add(uri)
            found.append(node)
    return found


def _duration_ms(item: dict) -> int:
    playback = ((item.get("decorations") or {}).get("playback") or {})
    return int(playback.get("duration_ms") or item.get("duration_ms") or 0)


def _position_ms(state: dict) -> int:
    position = state.get("position") or {}
    if isinstance(position, (int, float)):
        return int(position)
    return int(position.get("position_ms") or 0)


def _volume(state: dict) -> int | None:
    volume = state.get("volume")
    if isinstance(volume, dict):
        volume = volume.get("volume", volume.get("percent"))
    if volume is None:
        return None
    volume = float(volume)
    return round(volume * 100) if volume <= 1.0 and not float(volume).is_integer() else int(volume)


def _options(state: dict) -> dict:
    return state.get("options") or {}


def _shuffle(state: dict) -> bool:
    return bool(_options(state).get("shuffle") or _options(state).get("shuffling_context"))


def _repeat(state: dict) -> str:
    opts = _options(state)
    if opts.get("repeat_track") or opts.get("repeating_track"):
        return "track"
    if opts.get("repeat_context") or opts.get("repeating_context"):
        return "context"
    return "off"


def _playing(state: dict) -> bool:
    return str(state.get("status", "")).lower() in ("playing", "buffering")


# ---------------------------------------------------------------------------
# The backend interface (see spotifactory/backend)
# ---------------------------------------------------------------------------

def has_login() -> bool:
    """Soloist is running and someone has signed it in (picked the box in a
    Spotify app)."""
    from spotifactory import player_login
    return player_login.signed_in()


def pick_uri(uris: list[str]) -> str | None:
    from spotifactory.spotify import pick_uri as spotify_pick
    return spotify_pick(uris)


def _track_details(item: dict) -> tuple[str, str, str | None]:
    """(artist, album name, album link) for the playing item: from Soloist,
    or the track's public page when Soloist left them out (playlists)."""
    album, artists = _album(item), _artists(item)
    artist = ", ".join(_name(a) for a in artists)
    album_name, album_uri = _name(album), album.get("uri")
    uri = str(item.get("uri", ""))
    if (not artist or not album_uri) and uri.startswith("spotify:track:"):
        from spotifactory import spotify_public
        try:
            page = spotify_public.track(uri)
            artist = artist or page["artist"]
            album_name = album_name or page["album_name"]
            album_uri = album_uri or page["album_uri"]
        except Exception as e:
            print(f"[soloist] public page for {uri}: {e}", flush=True)
    return artist, album_name, album_uri


def get_now_playing(include_paused: bool = False) -> NowPlayingInfo | None:
    state = get_state()
    item = state.get("item") or {}
    if not item.get("uri"):
        return None
    playing = _playing(state)
    if not playing and not include_paused:
        return None
    artist, album_name, album_uri = _track_details(item)
    context = state.get("context") or {}
    from spotifactory import network_speakers
    chosen = network_speakers.chosen()
    return NowPlayingInfo(
        track_name=_name(item),
        artist_name=artist,
        album_name=album_name,
        album_uri=album_uri,
        artwork_url=cover_url(item) or cover_url(_album(item)),
        shuffle_active=_shuffle(state),
        context_uri=context.get("uri"),
        is_playing=playing,
        device_name=chosen[1] if chosen else "Spotifactory",
        track_uri=item.get("uri"),
        track_number=item.get("track_number"),
        progress_ms=_position_ms(state),
        duration_ms=_duration_ms(item),
        repeat_state=_repeat(state),
        total_tracks=None,
    )


# The tag this box last played, so putting it back during the autoplay that
# followed its album carries on with the autoplay (as in spotify.py).
_last_tag_uri: str | None = None


def _in_context(state: dict, uri: str, last: str | None = None) -> bool:
    """`uri` (an album or playlist) is what Soloist has loaded, or it's the
    last tag and Soloist is on the autoplay after it. The current track being
    on the album isn't enough: it may be playing from a playlist."""
    context = str((state.get("context") or {}).get("uri") or "")
    if context == uri:
        return True
    loaded = bool((state.get("item") or {}).get("uri"))
    return uri == last and loaded and not context.startswith("spotify:album:")


_HOLD_SECS = 4.0
_HOLD_POLL_SECS = 0.5


def hold_volume(before: int | None, secs: float | None = None) -> None:
    """Taking over playback can raise Soloist's volume by itself (seen once:
    40 to 100 the first time the box became the playing device). For a few
    seconds after a takeover, put back the volume it had before if it went up,
    in the background so the screen doesn't wait. A volume someone lowers is
    left alone."""
    if before is None:
        return
    import threading
    import time

    def run() -> None:
        deadline = time.monotonic() + (_HOLD_SECS if secs is None else secs)
        while time.monotonic() < deadline:
            try:
                now = get_volume()
                if now is not None and now > before:
                    print(f"[soloist] volume jumped {before} -> {now} on takeover; "
                          f"putting it back", flush=True)
                    set_volume(before)
            except Exception as e:
                print(f"[soloist] volume check: {e}", flush=True)
                return
            time.sleep(_HOLD_POLL_SECS)
    threading.Thread(target=run, daemon=True, name="soloist-volume").start()


def _start(uri: str | None) -> None:
    """Make the box the playing device, then play `uri` (None: resume)."""
    global _last_tag_uri
    state = get_state()
    last, _last_tag_uri = _last_tag_uri, None   # set again only once it plays
    if not state.get("is_active"):
        hold_volume(_volume(state))
        _command("activate")
    if uri and not _in_context(state, uri, last):
        _command("play", uri=uri)
    else:
        resume()
    if uri:
        _last_tag_uri = uri


def play_tag(uri: str) -> TagPlay:
    from spotifactory import network_speakers
    if not has_login():
        return TagPlay(("Pick Spotifactory", "in Spotify app"))
    try:
        network_speakers.route_audio()          # a Cast/AirPlay speaker, if one is chosen
        _start(uri)
        network_speakers.after_play()
        return TagPlay()
    except Exception as e:
        print(f"[soloist] play {uri}: {e}", flush=True)
        return TagPlay(("Couldn't play", "try again"))


def stop_tag() -> None:
    pause()


def start_tag(uri: str) -> None:
    from spotifactory.backend import NoSpeakerError
    if not has_login():
        raise NoSpeakerError("Soloist isn't signed in")
    _start(uri)


def play_pause() -> bool | None:
    state = get_state()
    if not (state.get("item") or {}).get("uri"):
        return None
    if _playing(state):
        pause()
        return False
    resume()
    return True


def pause() -> None:
    _command("pause")


def pause_if_local() -> bool:
    """Everything plays on the box in this mode."""
    if _playing(get_state()):
        pause()
        return True
    return False


def resume() -> None:
    _command("play")          # play with no link resumes what's loaded


def next_track() -> None:
    _command("skip_next")


def prev_track() -> None:
    _command("skip_prev")


def seek(position_ms: int) -> None:
    _command("seek", position_ms=max(0, int(position_ms)))


def toggle_shuffle() -> bool | None:
    state = get_state()
    if not (state.get("item") or {}).get("uri"):
        return None
    new_state = not _shuffle(state)
    _command("set_shuffle", enabled=new_state)
    return new_state


def set_repeat(state: str) -> None:
    _command("set_repeat_context", enabled=state == "context")
    _command("set_repeat_track", enabled=state == "track")


def get_volume() -> int | None:
    return _volume(get_state())


def set_volume(percent: int) -> None:
    _command("set_volume", volume=max(0, min(100, int(percent))))


# --- Speakers ---------------------------------------------------------------------

def list_speakers() -> list[dict]:
    """The box's own speaker, then the Cast and AirPlay speakers it can play to."""
    from spotifactory import network_speakers
    rows = [{
        "id": BOX_SPEAKER_ID,
        "name": "Spotifactory",
        "type": "Speaker",
        "is_active": network_speakers.chosen() is None,
        "is_restricted": False,
    }]
    try:
        rows += network_speakers.speakers()
    except Exception as e:
        print(f"[soloist] network speakers: {e}", flush=True)
    return rows


def choose_speaker(device: dict) -> None:
    from spotifactory import network_speakers
    if network_speakers.is_network_id(device.get("id")):
        network_speakers.select(device)
    else:
        network_speakers.release()        # back to the box's own speaker


# --- Albums and playlists -------------------------------------------------------

def album_length_ms(album_uri: str) -> int | None:
    return None             # not in Soloist's details; the home screen copes without


def uri_name(uri: str) -> str:
    """An album's or playlist's name: from Soloist if it's what's playing,
    else from Spotify's public page."""
    try:
        context = get_state().get("context") or {}
        if context.get("uri") == uri and _name(context):
            return _name(context)
    except SoloistError:
        pass
    from spotifactory import spotify_public
    return spotify_public.oembed(uri)["title"] or uri.split(":")[1]


def tag_targets() -> list[dict]:
    """Write Tag: what's playing's album, and its playlist if it's playing from one."""
    state = get_state()
    item = state.get("item") or {}
    targets = []
    _, album_name, album_uri = _track_details(item) if item.get("uri") else ("", "", None)
    if album_uri:
        targets.append({"uri": album_uri, "label": album_name or "This album"})
    context = state.get("context") or {}
    if str(context.get("uri", "")).startswith("spotify:playlist:"):
        name = _name(context) or "This playlist"
        targets.append({"uri": context["uri"], "label": f"Playlist: {name}"})
    return targets


def playlist_info() -> dict | None:
    """Print Playlist: the playlist playing now. Its cover comes from
    Spotify's public page (Soloist doesn't send one); an auto playlist
    without one falls back to the track's cover, unlabelled."""
    state = get_state()
    context = state.get("context") or {}
    uri = str(context.get("uri", ""))
    if not uri.startswith("spotify:playlist:"):
        return None
    name, image_url = _name(context), cover_url(context)
    if not image_url or not name:
        from spotifactory import spotify_public
        try:
            page = spotify_public.oembed(uri)
            name = name or page["title"]
            image_url = image_url or page["image_url"]
        except Exception as e:
            print(f"[soloist] public page for {uri}: {e}", flush=True)
    labelled = bool(name)
    if not image_url:
        image_url = cover_url(state.get("item") or {})
        labelled = False
    if not image_url:
        return None
    return {"name": name or "Auto Playlist", "uri": uri, "image_url": image_url,
            "owner": "", "labelled": labelled}
