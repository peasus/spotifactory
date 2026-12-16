"""Pair Speaker and Pair Printer: the two ways a box pairs something.

A speaker is a classic Bluetooth pairing: the speaker goes into pairing
mode, the box lists what it finds (speakers and headphones only) and the
person picks theirs. The printer needs no list: the box looks for an Instax
(it advertises as INSTAX-...) and pairs the first one it sees.

The same steps run on their own from the main menu, inside Menu > Settings >
Bluetooth Devices, and as guided steps of first-time setup. They end on a
"done" step that each task supplies (speaker_done, printer_done), which says
where to go next. ctx.data["pair_result"] is "paired" when something paired.

In first-time setup (ctx.data["guided_setup"]) Back reads "Skip", and a step
skips itself when the box already has a speaker (or a printer).
"""
from __future__ import annotations

from spotifactory.tasks.base import Cancel, Continue, Done, PushMenu, Step, StepOutcome, TaskContext

SPEAKER_KEY = "SPOTIFACTORY_SPEAKER_MAC"
PRINTER_KEY = "INSTAX_BT_ADDRESS"
GUIDED = "guided_setup"

_FIND = {"action": "find"}
_SHOW_ALL = {"action": "show_all"}
_SEARCH_AGAIN = {"action": "search_again"}

SPEAKER_SCAN_SECS = 12
PRINTER_SCAN_SECS = 15


def _short(name: str, n: int = 14) -> str:
    return name[:n - 1] + "…" if len(name) > n else name


def _saved(key: str) -> str:
    import os
    return os.environ.get(key, "").strip().upper()


def _guided(ctx: TaskContext) -> bool:
    return bool(ctx.data.get(GUIDED))


def _back_label(ctx: TaskContext) -> str:
    return "Skip" if _guided(ctx) else "Back"


def _paired() -> list[dict]:
    try:
        from spotifactory.hardware.bluetooth import paired_devices
        return paired_devices()
    except Exception as e:
        print(f"[pairing] paired list: {e}", flush=True)
        return []


def has_speaker() -> bool:
    """A Bluetooth speaker is saved or paired, or a WiFi speaker is chosen:
    first-time setup doesn't ask for one then."""
    if _saved(SPEAKER_KEY):
        return True
    try:
        from spotifactory import network_speakers
        if network_speakers.chosen() is not None:
            return True
    except Exception:
        pass
    return any(d.get("audio") for d in _paired())


def has_printer() -> bool:
    """A printer is saved or paired: first-time setup doesn't ask for one then."""
    from spotifactory.hardware.bluetooth import is_instax
    return bool(_saved(PRINTER_KEY)) or any(is_instax(d) for d in _paired())


def bluetooth_speakers_on() -> bool:
    """Speaker Types has Bluetooth on (it is unless someone turned it off)."""
    try:
        from spotifactory import speaker_types
        return speaker_types.is_on(speaker_types.BLUETOOTH)
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Pair Speaker
# ---------------------------------------------------------------------------

def speaker_intro_menu(guided: bool = False):
    from spotifactory.menu.definitions import ItemDef, MenuDef
    return MenuDef("Pair Speaker", [
        ItemDef("Find my speaker", action="confirm", data=_FIND),
        ItemDef("Skip" if guided else "Back", action="cancel"),
    ], visible_rows=2, subtitle="Hold speaker's BT\nbutton till it blinks")


def speaker_list_menu(devices: list[dict], hidden: int, guided: bool = False):
    """The speakers found, then a way to see the rest, search again, or leave."""
    from spotifactory.menu.definitions import ItemDef, MenuDef
    items = [ItemDef(_short(d["name"], 20), action="confirm", data=d) for d in devices]
    if hidden:
        items.append(ItemDef(f"Not listed? All ({hidden})", action="confirm", data=_SHOW_ALL))
    items.append(ItemDef("Search again", action="confirm", data=_SEARCH_AGAIN))
    items.append(ItemDef("Skip" if guided else "Back", action="cancel"))
    subtitle = None if devices else "No speakers found"
    return MenuDef("Pick your speaker", items, visible_rows=3 if subtitle else 4,
                   subtitle=subtitle)


class SpeakerIntroStep(Step):
    """"Put the speaker in pairing mode" and Find / Back (Skip in setup)."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        ctx.data.pop("pair_result", None)
        guided = _guided(ctx)
        if guided and (not bluetooth_speakers_on() or has_speaker()):
            return Continue("speaker_done")
        return PushMenu(menu=speaker_intro_menu(guided),
                        on_confirm=Continue("speaker_scan"),
                        on_cancel=Continue("speaker_done"))


class SpeakerScanStep(Step):
    """Looks for speakers and lists them. The printer and anything that
    isn't for listening (phones, TVs, watches) stay out of the list, behind
    "Not listed? All", in case a speaker doesn't say what it is."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        self.status = "Looking for speakers"
        if ctx.dry_run:
            devices = [{"mac": "AA:BB:CC:DD:EE:FF", "name": "Speaker", "audio": True}]
        else:
            try:
                from spotifactory.hardware.bluetooth import scan_devices
                devices = scan_devices(timeout=SPEAKER_SCAN_SECS, details=True)
            except Exception as e:
                print(f"[pairing] speaker scan: {e}", flush=True)
                self.show_for(f"BT error: {str(e)[:20]}", 3.0)
                return Continue("pair_speaker")
        from spotifactory.hardware.bluetooth import is_instax
        others = [d for d in devices if not is_instax(d)]
        speakers = [d for d in others if d.get("audio")]
        ctx.data["bt_others"] = others
        return PushMenu(menu=speaker_list_menu(speakers, len(others) - len(speakers),
                                               _guided(ctx)),
                        on_confirm=Continue("speaker_pair"),
                        on_cancel=Continue("speaker_done"))


class SpeakerPairStep(Step):
    def run(self, ctx: TaskContext) -> StepOutcome:
        picked = ctx.data.get("selected") or {}
        if picked == _SEARCH_AGAIN:
            return Continue("speaker_scan")
        if picked == _SHOW_ALL:
            from spotifactory.menu.definitions import ItemDef, MenuDef
            items = [ItemDef(_short(d["name"], 20), action="confirm", data=d)
                     for d in ctx.data.get("bt_others", [])]
            items.append(ItemDef("Back", action="cancel"))
            return PushMenu(menu=MenuDef("All devices", items, visible_rows=4),
                            on_confirm=Continue("speaker_pair"),
                            on_cancel=Continue("pair_speaker"))
        mac = picked.get("mac")
        if not mac:
            return Continue("speaker_done")
        name = _short(picked.get("name", mac))
        if ctx.dry_run:
            self.show_for(f"Would pair {name}", 2.0)
            ctx.data["pair_result"] = "paired"
            return Continue("speaker_done")

        from spotifactory.hardware.bluetooth import (
            move_sink_inputs,
            pair_and_configure,
            set_bt_audio_output,
        )
        from spotifactory.settings import save_setting
        self.status = f"Pairing {name}..."
        try:
            pair_and_configure(mac)
            set_bt_audio_output(mac)
        except Exception as e:
            print(f"[pairing] speaker pair error: {e}", flush=True)
            self.show_for(str(e)[:21] or "Couldn't pair", 3.0)
            return Continue("pair_speaker")         # try again, or Back/Skip
        save_setting(SPEAKER_KEY, mac)
        self.status = "Switching audio..."
        move_sink_inputs(mac)                       # a playing stream moves now
        self.show_for(f"Paired! {name}", 2.0)
        ctx.data["pair_result"] = "paired"
        return Continue("speaker_done")


# ---------------------------------------------------------------------------
# Pair Printer
# ---------------------------------------------------------------------------

def printer_intro_menu(guided: bool = False):
    from spotifactory.menu.definitions import ItemDef, MenuDef
    return MenuDef("Pair Printer", [
        ItemDef("Find my printer", action="confirm", data=_FIND),
        ItemDef("Skip" if guided else "Back", action="cancel"),
    ], visible_rows=2, subtitle="Turn on your Instax,\nclose the Instax app")


class PrinterIntroStep(Step):
    def run(self, ctx: TaskContext) -> StepOutcome:
        ctx.data.pop("pair_result", None)
        guided = _guided(ctx)
        if guided and has_printer():
            return Continue("printer_done")
        return PushMenu(menu=printer_intro_menu(guided),
                        on_confirm=Continue("printer_find"),
                        on_cancel=Continue("printer_done"))


class PrinterFindStep(Step):
    """Looks for an Instax and goes straight to pairing it: no list, unless
    there are two printers in range."""

    def __init__(self) -> None:
        super().__init__()
        self.artist = ""
        self.detail = ""

    def run(self, ctx: TaskContext) -> StepOutcome:
        from spotifactory.hardware.bluetooth import is_instax
        self.artist = self.detail = ""
        self.status = "Looking for printer"
        if ctx.dry_run:
            printers = [{"mac": "FA:AB:BC:01:02:03", "name": "INSTAX-12345678"}]
        else:
            try:
                from spotifactory.hardware.bluetooth import scan_devices
                found = scan_devices(timeout=PRINTER_SCAN_SECS,
                                     until=lambda name: is_instax({"name": name}))
            except Exception as e:
                print(f"[pairing] printer scan: {e}", flush=True)
                self.show_for(f"BT error: {str(e)[:20]}", 3.0)
                return Continue("pair_printer")
            printers = [d for d in found if is_instax(d)]
        if not printers:
            self.status = "No printer found"
            self.artist = "Is it turned on?"
            self.show_for(self.status, 3.0)
            self.artist = ""
            return Continue("pair_printer")
        if len(printers) == 1:
            ctx.data["selected"] = printers[0]
            return Continue("printer_pair")
        from spotifactory.menu.definitions import ItemDef, MenuDef
        items = [ItemDef(_short(d["name"], 20), action="confirm", data=d) for d in printers]
        items.append(ItemDef(_back_label(ctx), action="cancel"))
        return PushMenu(menu=MenuDef("Which printer?", items, visible_rows=4),
                        on_confirm=Continue("printer_pair"),
                        on_cancel=Continue("printer_done"))


class PrinterPairStep(Step):
    def run(self, ctx: TaskContext) -> StepOutcome:
        picked = ctx.data.get("selected") or {}
        mac = picked.get("mac")
        if not mac:
            return Continue("printer_done")
        name = _short(picked.get("name", mac))
        if ctx.dry_run:
            self.show_for(f"Would pair {name}", 2.0)
            ctx.data["pair_result"] = "paired"
            return Continue("printer_done")

        from spotifactory.hardware.bluetooth import instax_classic_addr, pair_and_configure
        from spotifactory.settings import save_setting
        # The Instax advertises on BLE; printing talks to its classic address.
        classic_mac = instax_classic_addr(mac)
        self.status = f"Pairing {name}..."
        try:
            pair_and_configure(classic_mac, connect=False)
        except Exception as e:
            print(f"[pairing] instax pair error: {e}", flush=True)
            self.show_for(str(e)[:21] or "Couldn't pair", 3.0)
            return Continue("pair_printer")
        # Applies now (printing skips the BLE scan) and on the next boot.
        save_setting(PRINTER_KEY, classic_mac)
        self.show_for("Printer ready!", 2.0)
        ctx.data["pair_result"] = "paired"
        return Continue("printer_done")


# ---------------------------------------------------------------------------
# Where each task goes after pairing
# ---------------------------------------------------------------------------

class NextStep(Step):
    """First-time setup: on to the next setup step, paired or skipped."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        return Continue()


class FinishStep(Step):
    """On its own from the menu: home after pairing, the menu after Back."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        return Done() if ctx.data.get("pair_result") == "paired" else Cancel()


class BackToDevicesStep(Step):
    """In Bluetooth Devices: back to the list, which now shows it."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        return Continue("devices")


SPEAKER_STEPS = [
    ("pair_speaker", SpeakerIntroStep),
    ("speaker_scan", SpeakerScanStep),
    ("speaker_pair", SpeakerPairStep),
]
PRINTER_STEPS = [
    ("pair_printer", PrinterIntroStep),
    ("printer_find", PrinterFindStep),
    ("printer_pair", PrinterPairStep),
]
# First-time setup, after the speaker key: a speaker, then the printer.
SETUP_PAIRING_STEPS = [
    *SPEAKER_STEPS, ("speaker_done", NextStep),
    *PRINTER_STEPS, ("printer_done", NextStep),
]
