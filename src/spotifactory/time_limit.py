"""Give up waiting for a slow call after a while."""
from __future__ import annotations

import threading
from typing import Callable, TypeVar

T = TypeVar("T")


def within(seconds: float, fn: Callable[[], T], default: T) -> T:
    """fn()'s result, or `default` if it hasn't finished in time. The call
    carries on in the background: a network call without internet can't be
    interrupted (a name lookup has no time limit of its own), only left."""
    result: list = []

    def run() -> None:
        try:
            result.append((fn(), None))
        except Exception as e:
            result.append((default, e))

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if not result:
        return default
    value, error = result[0]
    if error is not None:
        raise error
    return value
