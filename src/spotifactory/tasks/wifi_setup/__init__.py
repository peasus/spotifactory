from spotifactory.tasks.reauth import SETUP_STEPS, GuidedSetup
from spotifactory.tasks.reauth.steps import QRAuthStep
from spotifactory.tasks.wifi_setup.steps import WifiSetupStep


class WifiSetupTask(GuidedSetup):
    """The setup hotspot, then the Spotify login if there isn't one yet, and
    the rest of first-time setup (speaker key, speaker, printer).
    Menu (or Back) leaves it for the main menu, as for the first-boot login."""
    name = "wifi_setup"
    cancel_to_menu = True
    steps = [
        ("wifi", WifiSetupStep),
        ("qr_auth", QRAuthStep),
        *SETUP_STEPS,
    ]
