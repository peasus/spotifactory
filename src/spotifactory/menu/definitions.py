from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ItemDef:
    label: str
    task: Any = None          # Task subclass to instantiate and run
    submenu: str | None = None  # key in the menus catalog
    action: str | None = None   # "back", "home", "reboot", "shutdown", "confirm", "cancel"
    data: Any = None            # arbitrary payload stored in ctx.data["selected"] on confirm
    backend: str | tuple[str, ...] | None = None  # only shown with this backend (or these)
    when: Any = None            # optional callable: shown only while it returns True

    def shown(self) -> bool:
        if self.when is not None and not self.when():
            return False
        if self.backend is None:
            return True
        from spotifactory import backend
        wanted = (self.backend,) if isinstance(self.backend, str) else self.backend
        return backend.name() in wanted


@dataclass
class MenuDef:
    title: str
    items: list[ItemDef] = field(default_factory=list)
    visible_rows: int = 4
    subtitle: str | None = None
    selected: int = 0           # the row the cursor starts on
