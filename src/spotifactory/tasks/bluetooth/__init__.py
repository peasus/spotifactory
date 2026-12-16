from spotifactory.tasks.base import Task
from spotifactory.tasks.bluetooth.pairing import (
    PRINTER_STEPS,
    SPEAKER_STEPS,
    BackToDevicesStep,
    FinishStep,
)
from spotifactory.tasks.bluetooth.steps import ActStep, ChosenStep, DevicesStep


class BluetoothTask(Task):
    """Menu > Settings > Bluetooth Devices: paired devices and their state
    (connect, use as speaker, forget), then "+ Pair Speaker" and
    "+ Pair Printer", which come back to the list."""
    name = "bluetooth"
    steps = [
        ("devices", DevicesStep),
        ("chosen", ChosenStep),
        ("act", ActStep),
        *SPEAKER_STEPS,
        ("speaker_done", BackToDevicesStep),
        *PRINTER_STEPS,
        ("printer_done", BackToDevicesStep),
    ]


class PairSpeakerTask(Task):
    """Menu > Pair Speaker: put the speaker in pairing mode, pick it from a
    list of speakers. Home once it's paired; Back goes back to the menu."""
    name = "pair_speaker"
    cancel_to_menu = True
    steps = [*SPEAKER_STEPS, ("speaker_done", FinishStep)]


class PairPrinterTask(Task):
    """Menu > Pair Printer: turn the Instax on, and the box finds and pairs
    it by itself. Home once it's paired; Back goes back to the menu."""
    name = "pair_printer"
    cancel_to_menu = True
    steps = [*PRINTER_STEPS, ("printer_done", FinishStep)]
