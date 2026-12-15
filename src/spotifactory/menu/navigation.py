from dataclasses import dataclass

from spotifactory.menu.definitions import MenuDef, ItemDef


@dataclass
class NavState:
    menu: MenuDef
    selected_index: int = 0
    scroll_offset: int = 0

    def move_up(self) -> None:
        if self.selected_index > 0:
            self.selected_index -= 1
            self._clamp_scroll()

    def move_down(self) -> None:
        if self.selected_index < len(self.items) - 1:
            self.selected_index += 1
            self._clamp_scroll()

    def _clamp_scroll(self) -> None:
        if self.selected_index < self.scroll_offset:
            self.scroll_offset = self.selected_index
        elif self.selected_index >= self.scroll_offset + self.menu.visible_rows:
            self.scroll_offset = self.selected_index - self.menu.visible_rows + 1

    @property
    def items(self) -> list[ItemDef]:
        """The menu's items that apply now (some are for one music service)."""
        return [i for i in self.menu.items if i.shown()]

    @property
    def selected_item(self) -> ItemDef:
        items = self.items
        return items[min(self.selected_index, len(items) - 1)]

    @property
    def visible_items(self) -> list[tuple[int, ItemDef]]:
        start = self.scroll_offset
        return [
            (start + i, item)
            for i, item in enumerate(self.items[start : start + self.menu.visible_rows])
        ]


class NavStack:
    def __init__(self, root: MenuDef) -> None:
        self._stack: list[NavState] = [NavState(root)]

    @property
    def current(self) -> NavState:
        return self._stack[-1]

    def push(self, menu: MenuDef) -> None:
        state = NavState(menu)
        if menu.selected:
            state.selected_index = max(0, min(menu.selected, len(state.items) - 1))
            state._clamp_scroll()
        self._stack.append(state)

    def pop(self) -> bool:
        if len(self._stack) > 1:
            self._stack.pop()
            return True
        return False

    @property
    def depth(self) -> int:
        return len(self._stack)
