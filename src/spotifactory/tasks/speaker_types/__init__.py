from spotifactory.tasks.base import Task
from spotifactory.tasks.reauth.steps import PLAYER_SETUP_STEPS
from spotifactory.tasks.speaker_types.steps import (
    ConnectOnStep,
    ConnectQRStep,
    ListStep,
    ToggleStep,
)


class SpeakerTypesTask(Task):
    """Menu > Speaker Types: which kinds of speaker Choose Speaker lists."""
    name = "speaker_types"
    cancel_to_menu = True          # Back returns to the main menu
    steps = [
        ("list", ListStep),
        ("toggle", ToggleStep),
        ("qr_auth", ConnectQRStep),
        ("connect_on", ConnectOnStep),
        *PLAYER_SETUP_STEPS,
    ]
