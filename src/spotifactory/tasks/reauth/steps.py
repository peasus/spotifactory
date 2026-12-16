from __future__ import annotations

import os
import threading
import uuid

from spotifactory.tasks.base import Cancel, Continue, Done, Step, StepOutcome, TaskContext


def _make_qr(url: str):
    """Generate a QR code as a mode-1 PIL Image. Auto-selects V2 or V3."""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_L
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_L, box_size=2, border=0)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="white", back_color="black")
    return img.get_image().convert("1")


class QRAuthStep(Step):
    """Shows a scannable QR code + shortened URL for the PKCE relay auth flow.

    The runner renders this step's qr_image + session_url as a full-screen QR
    display. Pressing Up cancels and returns to the main menu.
    """

    # Spotify Simple has no Spotify login, so the step lets it pass; turning
    # Spotify Connect on (Speaker Types) asks for the login from Simple mode.
    skip_in_simple = True

    def __init__(self) -> None:
        super().__init__()
        self._cancel = threading.Event()
        self._show_url: bool = False
        self.qr_image = None   # PIL Image — set once QR is ready, read by runner
        self.session_url: str = ""

    def cancel(self) -> None:
        self._cancel.set()

    def toggle_url(self) -> None:
        self._show_url = not self._show_url

    def run(self, ctx: TaskContext) -> StepOutcome:
        from spotipy.oauth2 import SpotifyPKCE
        from spotifactory.spotify import SCOPES
        from spotifactory import player_login
        from spotifactory.auth_server import _poll_for_code, _post_register, new_key_request
        from spotifactory import backend

        if self.skip_in_simple and backend.is_simple():
            return Continue()     # simple mode: no Spotify login, just the speaker key
        self.status = "Preparing..."
        relay_url = os.environ["RELAY_URL"].rstrip("/")
        session_id = uuid.uuid4().hex[:8]

        auth = SpotifyPKCE(
            client_id=os.environ["SPOTIPY_CLIENT_ID"],
            redirect_uri=f"{relay_url}/callback",
            scope=" ".join(SCOPES),
            open_browser=False,
        )
        authorize_url = auth.get_authorize_url(state=session_id)
        # The same page then asks for the speaker's API key (SpeakerKeyStep).
        key = new_key_request(player_login.has_key()) if player_login.installed() else None
        try:
            _post_register(relay_url, session_id, authorize_url, key=key)
        except OSError as e:  # URLError, DNS, timeouts: relay unreachable
            print(f"[reauth] can't reach login relay {relay_url!r}: {e}", flush=True)
            self.show_for("Can't reach login", 3.0)
            return Cancel()

        session_url = f"{relay_url}/{session_id}"

        self.status = "Scan QR to connect"
        self.session_url = session_url
        self.qr_image = _make_qr(session_url)

        print(f"[reauth] visit {self.session_url}", flush=True)

        code = _poll_for_code(
            relay_url,
            session_id,
            terminate=self._cancel.is_set,
        )

        self.qr_image = None  # stop QR rendering while we wrap up

        if not code or self._cancel.is_set():
            return Cancel()

        self.status = "Connecting..."
        auth.get_access_token(code, check_cache=False)

        import spotipy as _spotipy
        from spotifactory.spotify import _set_client
        _set_client(_spotipy.Spotify(auth_manager=auth))

        if key:
            ctx.data["key_session"] = (relay_url, session_id, key["secret"])
        self.show_for("Spotify connected!", 2.0)
        return Continue()


class SpeakerKeyStep(Step):
    """Gets the box's Soloist API key (player_login.py) from the setup page.

    Right after Connect Spotify, the phone is already on that page, which
    goes on to the key: "Get my speaker key" (Spotify's page: log in,
    Generate, Copy), then paste. On its own (a box set up before Soloist,
    or one that lost its key) it shows a QR code for a page that only
    asks for the key. A box that already has a key can keep it. Back skips.
    It always moves on to the next step (picking the box in Spotify).
    """

    def __init__(self) -> None:
        super().__init__()
        self._cancel = threading.Event()
        self._show_url: bool = False
        self.qr_image = None
        self.session_url: str = ""
        self.qr_lines: list[str] = []
        self.artist: str = ""
        self.detail: str = ""

    def cancel(self) -> None:
        self._cancel.set()

    def toggle_url(self) -> None:
        self._show_url = not self._show_url

    def run(self, ctx: TaskContext) -> StepOutcome:
        from spotifactory import player_login
        from spotifactory.auth_server import _post_register, new_key_request, poll_for_key
        if not player_login.installed():
            return Continue()          # not downloaded yet: the updater fetches it
        session = ctx.data.pop("key_session", None)
        if session:
            relay_url, session_id, secret = session
            self.status = "On your phone:"
            self.artist = "get speaker key"
            self.detail = "and paste it"
        else:
            relay_url = os.environ["RELAY_URL"].rstrip("/")
            session_id = uuid.uuid4().hex[:8]
            key = new_key_request(player_login.has_key())
            secret = key["secret"]
            try:
                _post_register(relay_url, session_id, None, key=key)
            except OSError as e:
                print(f"[player] can't reach setup relay {relay_url!r}: {e}", flush=True)
                self.show_for("Can't reach setup", 3.0)
                return Continue()
            self.session_url = f"{relay_url}/{session_id}"
            self.qr_lines = ["Scan to set", "up speaker", ""]
            self.status = "Scan to set up"
            self.qr_image = _make_qr(self.session_url)
        while not self._cancel.is_set():
            got = poll_for_key(relay_url, session_id, secret, terminate=self._cancel.is_set)
            if not got:
                break
            if got.get("keep"):
                break
            self.qr_image = None
            self.status = "Saving key..."
            if player_login.save_key(got["key"]):
                self.show_for("Speaker key saved", 2.0)
                break
            # The page checks the format, so this is Soloist itself saying no.
            self.show_for("Key didn't work", 3.0)
            break
        self.qr_image = None
        return Continue()


class PickSpeakerStep(Step):
    """Signs the box's player in: Soloist only takes a Spotify sign-in over
    Spotify Connect, so this asks for "Spotifactory" to be picked in the
    Spotify app once, and moves on by itself when it has been. Done at once
    when the player is already signed in. Back skips it."""

    def __init__(self) -> None:
        super().__init__()
        self._cancel = threading.Event()
        self.artist: str = ""
        self.detail: str = ""

    def cancel(self) -> None:
        self._cancel.set()

    def run(self, ctx: TaskContext) -> StepOutcome:
        from spotifactory import player_login
        if not player_login.installed() or not player_login.has_key():
            return Done()
        if player_login.signed_in():
            return Done()
        self.status = "In Spotify, tap"
        self.artist = "the speaker icon,"
        self.detail = "pick Spotifactory"
        if player_login.wait_for_sign_in(self._cancel.is_set):
            self.artist = self.detail = ""
            self.show_for("Box can play now!", 2.0)
        return Done()


# The box's player, after Connect Spotify in every setup flow.
PLAYER_SETUP_STEPS = [
    ("speaker_key", SpeakerKeyStep),
    ("pick_speaker", PickSpeakerStep),
]
PlayerLoginStep = PickSpeakerStep          # older name
