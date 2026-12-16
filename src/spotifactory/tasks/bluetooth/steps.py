from __future__ import annotations

from spotifactory.tasks.base import (
    Cancel,
    Continue,
    Done,
    PushMenu,
    Step,
    StepOutcome,
    TaskContext,
)
from spotifactory.tasks.bluetooth.pairing import PRINTER_KEY, SPEAKER_KEY

PAIR_SPEAKER = {"action": "pair_speaker"}
PAIR_PRINTER = {"action": "pair_printer"}


def _short(name: str, n: int = 14) -> str:
    return name[:n - 1] + "…" if len(name) > n else name


def _saved(key: str) -> str:
    import os
    return os.environ.get(key, "").strip().upper()


def _role(device: dict) -> str:
    """"speaker" (the box's speaker), "printer", "audio" (another speaker) or ""."""
    mac = device["mac"].upper()
    if mac == _saved(SPEAKER_KEY):
        return "speaker"
    if mac == _saved(PRINTER_KEY) or device.get("name", "").upper().startswith("INSTAX"):
        return "printer"
    return "audio" if device.get("audio") else ""


def _state(device: dict) -> str:
    """One line on the device: what it's for, and whether it's connected."""
    role = {"speaker": "In use", "printer": "Printer"}.get(_role(device), "Paired")
    if _role(device) == "printer":
        return role
    return f"{role} - {'connected' if device.get('connected') else 'not connected'}"


def _devices_menu(devices: list[dict]):
    from spotifactory.menu.definitions import ItemDef, MenuDef
    items = []
    for d in devices:
        mark = " *" if d.get("connected") else ""
        items.append(ItemDef(label=_short(d["name"], 17) + mark, action="confirm", data=d))
    items.append(ItemDef("+ Pair Speaker", action="confirm", data=PAIR_SPEAKER))
    items.append(ItemDef("+ Pair Printer", action="confirm", data=PAIR_PRINTER))
    items.append(ItemDef("Back", action="cancel"))
    subtitle = "* = connected" if any(d.get("connected") for d in devices) else None
    return MenuDef("Bluetooth Devices", items, visible_rows=4, subtitle=subtitle)


def _device_actions_menu(device: dict):
    from spotifactory.menu.definitions import ItemDef, MenuDef
    role = _role(device)
    items = []
    if role in ("speaker", "audio") and not (role == "speaker" and device.get("connected")):
        items.append(ItemDef("Use as speaker" if role == "audio" else "Connect",
                             action="confirm", data={"action": "use"}))
    if device.get("connected") and role != "speaker":
        items.append(ItemDef("Disconnect", action="confirm", data={"action": "disconnect"}))
    items.append(ItemDef("Forget", action="confirm", data={"action": "forget"}))
    items.append(ItemDef("Back", action="cancel"))
    return MenuDef(_short(device["name"], 18), items, visible_rows=4, subtitle=_state(device))


def _confirm_forget_menu(device: dict):
    from spotifactory.menu.definitions import ItemDef, MenuDef
    return MenuDef(f"Forget {_short(device['name'], 11)}?", [
        ItemDef("Cancel", action="cancel"),
        ItemDef("Forget", action="confirm", data={"action": "forget_now"}),
    ], visible_rows=2, subtitle="Pair again to use it")


def with_saved_printer(devices: list[dict]) -> list[dict]:
    """The paired list, plus the saved printer if it isn't in it. Printing
    opens its own connection to INSTAX_BT_ADDRESS and doesn't need a lasting
    Bluetooth pairing, so a printer that prints fine is often not "paired"."""
    saved = _saved(PRINTER_KEY)
    if not saved or any(d["mac"].upper() == saved for d in devices):
        return devices
    return [*devices, {"mac": saved, "name": "Instax printer", "connected": False,
                       "audio": False, "saved_only": True}]


class DevicesStep(Step):
    """Paired devices and their state, then "+ Pair Speaker" and "+ Pair Printer"."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        self.status = "Bluetooth..."
        try:
            from spotifactory.hardware.bluetooth import paired_devices
            devices = paired_devices()
        except Exception as e:
            print(f"[bluetooth] paired list: {e}", flush=True)
            devices = []
        devices = with_saved_printer(devices)
        ctx.data["bt_paired"] = devices
        return PushMenu(menu=_devices_menu(devices),
                        on_confirm=Continue("chosen"), on_cancel=Cancel())


class ChosenStep(Step):
    """A device was picked: its actions, or Pair Speaker / Pair Printer."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        picked = ctx.data.get("selected")
        if not picked:
            return Continue("devices")
        if picked == PAIR_SPEAKER:
            return Continue("pair_speaker")
        if picked == PAIR_PRINTER:
            return Continue("pair_printer")
        ctx.data["bt_device"] = picked
        return PushMenu(menu=_device_actions_menu(picked),
                        on_confirm=Continue("act"), on_cancel=Continue("devices"))


class ActStep(Step):
    def run(self, ctx: TaskContext) -> StepOutcome:
        device = ctx.data.get("bt_device") or {}
        action = (ctx.data.get("selected") or {}).get("action")
        mac, name = device.get("mac", ""), _short(device.get("name", ""))
        if not mac:
            return Done()
        if action == "forget":
            return PushMenu(menu=_confirm_forget_menu(device),
                            on_confirm=Continue("act"), on_cancel=Continue("devices"))
        if ctx.dry_run:
            self.show_for(f"Would {action} {name}", 2.0)
            return Continue("devices")
        from spotifactory.hardware import bluetooth as bt
        from spotifactory.settings import save_setting
        if action == "use":
            self.status = f"Connecting {name}..."
            bt.reconnect(mac)
            if not bt.is_connected(mac):
                self.show_for("Turn it on, try again", 3.0)
                return Continue("devices")
            bt.set_bt_audio_output(mac)
            save_setting(SPEAKER_KEY, mac)
            bt.move_sink_inputs(mac)
            self.show_for(f"Using {name}", 2.0)
        elif action == "disconnect":
            self.status = f"Disconnecting {name}..."
            bt.disconnect(mac)
        elif action == "forget_now":
            self.status = f"Forgetting {name}..."
            if not device.get("saved_only") and not bt.forget(mac):
                self.show_for("Couldn't forget it", 2.0)
                return Continue("devices")
            for key in (SPEAKER_KEY, PRINTER_KEY):
                if _saved(key) == mac.upper():
                    save_setting(key, "")         # the reconnect loop lets it go too
            self.show_for(f"Forgot {name}", 2.0)
        return Continue("devices")
