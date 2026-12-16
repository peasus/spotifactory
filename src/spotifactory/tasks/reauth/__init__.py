from spotifactory.tasks.base import Task
from spotifactory.tasks.bluetooth.pairing import GUIDED, SETUP_PAIRING_STEPS
from spotifactory.tasks.reauth.steps import (
    PLAYER_SETUP_STEPS,
    PickSpeakerStep,
    QRAuthStep,
    SpeakerKeyStep,
)

# First-time setup after the login: the speaker key, then Pair Speaker and
# Pair Printer (each can be skipped, and is when the box already has one),
# then picking the box in the Spotify app, so the first song comes out of
# the new speaker.
SETUP_STEPS = [
    ("speaker_key", SpeakerKeyStep),
    *SETUP_PAIRING_STEPS,
    ("pick_speaker", PickSpeakerStep),
]


class GuidedSetup(Task):
    """A first-time setup task: its pairing steps say Skip, not Back."""

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        ctx.data[GUIDED] = True


class ReAuthTask(Task):
    """Menu > Settings > Connect Spotify (or Set Up Speaker): the login and
    the speaker key, no pairing."""
    name = "reauth"
    steps = [("qr_auth", QRAuthStep), *PLAYER_SETUP_STEPS]


class FirstBootLoginTask(GuidedSetup):
    """The login a new box opens on, then the rest of setup. Leaving it (Menu
    or Back) goes to the main menu, not the home screen, so the box can be
    set up another way."""
    name = "reauth"
    cancel_to_menu = True
    steps = [("qr_auth", QRAuthStep), *SETUP_STEPS]


class PlayerLoginTask(GuidedSetup):
    """Opened at startup when the app is signed in but the box's own player
    isn't set up: the speaker key if it has none, a speaker and the printer
    if it has none, then picking the box in the Spotify app, then the home
    screen."""
    name = "player_login"
    steps = list(SETUP_STEPS)
