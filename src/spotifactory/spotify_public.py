"""What Spotify's public web pages say about an album, playlist or track.

Simple mode (soloist_backend.py) has no Web API login, and Soloist leaves a
few things out of what it reports: during a playlist, the playlist's cover
and each track's artist and album. Spotify's public pages have them, with
no login:

* oEmbed (https://open.spotify.com/oembed?url=...): a title and a cover
  (300 px) for any album, playlist or track link;
* a track's page (https://open.spotify.com/track/<id>): its meta tags say
  "Artist · Album · Song · Year" and link the album and artist.

Answers are kept: albums and tracks don't change, and a playlist's cover
rarely does.
"""
from __future__ import annotations

import html
import json
import re
import threading
import urllib.parse
import urllib.request

_TIMEOUT = 8.0
_UA = "Mozilla/5.0 (X11; Linux aarch64) Spotifactory"
_URI = re.compile(r"^spotify:(album|playlist|track|artist|show|episode):([A-Za-z0-9]+)$")
_META = re.compile(r"<meta\s+[^>]*?(?:property|name)=\"([^\"]+)\"[^>]*?content=\"([^\"]*)\"", re.I)
_META_REVERSED = re.compile(r"<meta\s+[^>]*?content=\"([^\"]*)\"[^>]*?(?:property|name)=\"([^\"]+)\"", re.I)
_LINK = re.compile(r"^https?://open\.spotify\.com/(?:intl-[\w-]+/)?(album|artist|playlist|track)/([A-Za-z0-9]+)")

_lock = threading.Lock()
_oembed_cache: dict[str, dict] = {}
_track_cache: dict[str, dict] = {}


def web_link(uri: str) -> str | None:
    m = _URI.match(uri or "")
    return f"https://open.spotify.com/{m.group(1)}/{m.group(2)}" if m else None


def spotify_uri(link: str) -> str | None:
    m = _LINK.match(link or "")
    return f"spotify:{m.group(1)}:{m.group(2)}" if m else None


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        return resp.read(2_000_000).decode("utf-8", "replace")


def oembed(uri: str) -> dict:
    """{"title", "image_url"} for a spotify: URI (either may be "" / None).
    Raises on network errors."""
    with _lock:
        if uri in _oembed_cache:
            return _oembed_cache[uri]
    link = web_link(uri)
    if not link:
        raise ValueError(f"not a Spotify link: {uri!r}")
    data = json.loads(_get("https://open.spotify.com/oembed?url=" + urllib.parse.quote(link, safe="")))
    info = {"title": data.get("title") or "", "image_url": data.get("thumbnail_url") or None}
    with _lock:
        _oembed_cache[uri] = info
    return info


def parse_meta(page: str) -> dict[str, str]:
    """The page's <meta> tags (property or name → content), first one wins."""
    meta: dict[str, str] = {}
    for key, value in _META.findall(page):
        meta.setdefault(key.lower(), html.unescape(value))
    for value, key in _META_REVERSED.findall(page):
        meta.setdefault(key.lower(), html.unescape(value))
    return meta


def track_from_meta(meta: dict[str, str]) -> dict:
    """A track page's meta tags → {"name", "artist", "album_name",
    "album_uri", "image_url", "year"}."""
    parts = [p.strip() for p in (meta.get("og:description") or "").split("·")]
    artist = parts[0] if parts else ""
    album_name = parts[1] if len(parts) > 2 else ""
    year = next((p for p in reversed(parts) if re.fullmatch(r"\d{4}", p)), "")
    return {
        "name": meta.get("og:title") or "",
        "artist": artist,
        "album_name": album_name,
        "album_uri": spotify_uri(meta.get("music:album") or ""),
        "image_url": meta.get("og:image") or None,
        "year": year,
    }


def track(uri: str) -> dict:
    """What a track's public page says about it (see track_from_meta).
    Raises on network errors."""
    with _lock:
        if uri in _track_cache:
            return _track_cache[uri]
    link = web_link(uri)
    if not link or not uri.startswith("spotify:track:"):
        raise ValueError(f"not a Spotify track: {uri!r}")
    info = track_from_meta(parse_meta(_get(link)))
    with _lock:
        _track_cache[uri] = info
    return info
