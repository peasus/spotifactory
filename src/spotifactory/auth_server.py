"""PKCE Spotify auth via Cloudflare Worker relay.

Flow:
  1. Pi generates session_id + SpotifyPKCE object (code_verifier stored internally)
  2. Pi builds Spotify authorize URL that includes the code_challenge
  3. Pi POSTs {session_id, authorize_url} to the relay
  4. on_session_ready callback fires so OLED can display the session URL
  5. Pi polls relay GET /poll/{session_id} every second until code arrives
  6. Pi exchanges code via auth.get_access_token(code) — no client_secret needed
  7. Token saved to .cache; run_pkce_auth() returns True

Required env vars: RELAY_URL, SPOTIPY_CLIENT_ID
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable, Optional

POLL_INTERVAL = 1.5   # seconds between relay polls
POLL_TIMEOUT = 300.0  # give up after 5 minutes


def run_pkce_auth(on_session_ready: Optional[Callable[[str], None]] = None) -> bool:
    """Run PKCE relay auth flow. Calls on_session_ready(url) once registered.

    Returns True when the token has been saved to .cache, False on timeout.
    """
    from spotipy.oauth2 import SpotifyPKCE
    from spotifactory.spotify import SCOPES

    relay_url = os.environ["RELAY_URL"].rstrip("/")
    session_id = uuid.uuid4().hex[:8]

    auth = SpotifyPKCE(
        client_id=os.environ["SPOTIPY_CLIENT_ID"],
        redirect_uri=f"{relay_url}/callback",
        scope=" ".join(SCOPES),
        open_browser=False,
    )

    # get_authorize_url() generates code_verifier + code_challenge internally
    authorize_url = auth.get_authorize_url(state=session_id)

    _post_register(relay_url, session_id, authorize_url)

    session_url = f"{relay_url}/{session_id}"
    print(f"[auth] visit {session_url}", flush=True)

    if on_session_ready is not None:
        on_session_ready(session_url)

    code = _poll_for_code(relay_url, session_id)
    if not code:
        print("[auth] timed out waiting for Spotify code", flush=True)
        return False

    print("[auth] exchanging code for tokens", flush=True)
    auth.get_access_token(code, check_cache=False)
    print("[auth] token saved", flush=True)
    return True


_UA = {"User-Agent": "Spotifactory/1.0"}


def _post_register(relay_url: str, session_id: str, authorize_url: str | None,
                   key: dict | None = None) -> None:
    """Register a setup session with the relay. `key` asks the setup page to
    also take the box's Soloist API key: {"secret": ..., "has_key": bool}
    (see new_key_request). Without an authorize_url, the page only asks for
    the key."""
    body: dict = {"session_id": session_id}
    if authorize_url:
        body["authorize_url"] = authorize_url
    if key:
        body["key_secret"] = key["secret"]
        body["has_key"] = bool(key.get("has_key"))
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{relay_url}/register",
        data=data,
        headers={**_UA, "Content-Type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=10)


def new_key_request(has_key: bool) -> dict:
    """What _post_register needs for the key step: a secret only this box
    knows, which the relay wants before it hands the key over."""
    return {"secret": uuid.uuid4().hex + uuid.uuid4().hex, "has_key": has_key}


def poll_for_key(
    relay_url: str,
    session_id: str,
    secret: str,
    timeout: float = 900.0,
    terminate: Optional[Callable[[], bool]] = None,
) -> Optional[dict]:
    """Poll the relay until the setup page sends the key. Returns {"key": ...}
    or {"keep": True} (the box already had a key and they kept it), or None
    on timeout / terminate(). The relay hands it over once and forgets it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if terminate is not None and terminate():
            return None
        try:
            req = urllib.request.Request(
                f"{relay_url}/poll-key/{session_id}",
                headers={**_UA, "X-Key-Secret": secret},
            )
            resp = urllib.request.urlopen(req, timeout=5)
            body = json.loads(resp.read())
            if body.get("keep") or body.get("key"):
                return body
        except urllib.error.HTTPError as e:
            if e.code not in (404, 410):
                print(f"[auth] key poll: HTTP {e.code}", flush=True)
        except (OSError, ValueError) as e:
            print(f"[auth] key poll failed, retrying: {e}", flush=True)
        time.sleep(POLL_INTERVAL)
    return None


def _poll_for_code(
    relay_url: str,
    session_id: str,
    timeout: float = POLL_TIMEOUT,
    terminate: Optional[Callable[[], bool]] = None,
) -> Optional[str]:
    """Poll the relay until the auth code arrives, timeout expires, or terminate() is True."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if terminate is not None and terminate():
            return None
        try:
            req = urllib.request.Request(
                f"{relay_url}/poll/{session_id}", headers=_UA
            )
            resp = urllib.request.urlopen(req, timeout=5)
            body = json.loads(resp.read())
            return body["code"]
        except urllib.error.HTTPError as e:
            if e.code == 404:
                time.sleep(POLL_INTERVAL)
            else:
                raise
        except (OSError, ValueError) as e:
            # A blip (DNS not ready just after joining WiFi, a dropped
            # connection): keep the login screen up and try again.
            print(f"[auth] poll failed, retrying: {e}", flush=True)
            time.sleep(POLL_INTERVAL)
    return None


