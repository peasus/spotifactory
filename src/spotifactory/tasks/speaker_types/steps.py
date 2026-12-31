"""Menu > Speaker Types: tick which kinds of speaker Choose Speaker lists
(speaker_types.py). Each press turns one type on or off and the list comes
back with the cursor where it was. Turning Spotify Connect on asks for the
Connect Spotify sign-in right then, if the box doesn't have one yet."""
from __future__ import annotations

import os

from spotifactory.tasks.base import (
    Cancel,
    Continue,
    PushMenu,
    Step,
    StepOutcome,
    TaskContext,
)
from spotifactory.tasks.reauth.steps import QRAuthStep

_INDEX = "speaker_types_index"


def _menu(cursor: int = 0):
    from spotifactory import speaker_types as st
    from spotifactory.menu.definitions import ItemDef, MenuDef
    on = st.enabled()
    items = [ItemDef(f"[{'x' if t in on else ' '}] {st.LABELS[t]}",
                     action="confirm", data={"type": t})
             for t in st.ALL]
    items.append(ItemDef("Back", action="cancel"))
    return MenuDef("Speaker Types", items, visible_rows=4, selected=cursor)


def _connect_on() -> None:
    from spotifactory import backend, services, speaker_types
    from spotifactory.settings import save_setting
    speaker_types.set_on(speaker_types.CONNECT, True)
    save_setting(backend.BACKEND_KEY, backend.SPOTIFY)
    services.apply(backend.SPOTIFY)


def _connect_off() -> None:
    """Spotify Simple: the box's own Soloist only, no Web API. A Spotify
    Connect speaker chosen in Choose Speaker is let go."""
    from spotifactory import backend, services, speaker_types
    from spotifactory.settings import save_setting
    speaker_types.set_on(speaker_types.CONNECT, False)
    save_setting(backend.BACKEND_KEY, backend.SOLOIST)
    services.apply(backend.SOLOIST)
    for key in ("SPOTIFACTORY_DEVICE_ID", "SPOTIFACTORY_DEVICE_NAME",
                "SPOTIFACTORY_DEVICE_RESTRICTED"):
        if os.environ.get(key):
            save_setting(key, "")


def _turned_off(kind: str) -> None:
    """A speaker of a type that's now off stops being the chosen one."""
    from spotifactory import network_speakers, sonos_direct, speaker_types
    if kind == speaker_types.SONOS:
        sonos_direct.release()
    elif kind in (speaker_types.AIRPLAY, speaker_types.CAST):
        network_speakers.forget_if_disabled()


class ListStep(Step):
    def run(self, ctx: TaskContext) -> StepOutcome:
        return PushMenu(menu=_menu(ctx.data.get(_INDEX, 0)),
                        on_confirm=Continue("toggle"), on_cancel=Cancel())


class ToggleStep(Step):
    def run(self, ctx: TaskContext) -> StepOutcome:
        from spotifactory import speaker_types as st
        kind = (ctx.data.get("selected") or {}).get("type")
        if kind not in st.ALL:
            return Continue("list")
        ctx.data[_INDEX] = st.ALL.index(kind)
        label = st.LABELS[kind].replace(" (beta)", "")
        on = kind not in st.enabled()
        if not on and not (st.enabled() - {kind}):
            self.show_for("Keep one type on", 2.0)
            return Continue("list")
        if ctx.dry_run:
            self.show_for(f"Would turn {label} {'on' if on else 'off'}", 1.5)
            return Continue("list")
        self.status = "Saving..."
        if kind == st.CONNECT:
            if on:
                from spotifactory import spotify, wifi
                if not wifi.online():
                    self.show_for("No internet", 3.0)
                    return Continue("list")
                if not spotify.has_login():
                    return Continue("qr_auth")       # sign in first, then switch
                _connect_on()
            else:
                _connect_off()
        else:
            st.set_on(kind, on)
            if not on:
                _turned_off(kind)
        self.show_for(f"{label} {'on' if on else 'off'}", 1.5)
        return Continue("list")


class ConnectQRStep(QRAuthStep):
    """The Connect Spotify sign-in, asked for from Spotify Simple."""
    skip_in_simple = False


class ConnectOnStep(Step):
    """Signed in: switch to Spotify with Connect speakers, then on to the
    speaker key and picking the box if they're still needed."""

    def run(self, ctx: TaskContext) -> StepOutcome:
        self.status = "Switching..."
        if not ctx.dry_run:
            _connect_on()
        self.show_for("Spotify Connect on", 2.0)
        return Continue()
