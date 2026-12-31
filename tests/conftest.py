"""
Mock Raspberry Pi hardware modules that are unavailable on development machines.
These are inserted into sys.modules before any test imports so that files like
renderer_oled.py (which do `import board` at the top level) can be imported
without error.
"""
import sys
from unittest.mock import MagicMock

import pytest

for _mod in [
    "board", "digitalio", "busio", "adafruit_ssd1306",
    "RPi", "RPi.GPIO",
    "luma", "luma.core", "luma.core.error", "luma.core.interface", "luma.core.interface.serial",
    "luma.oled", "luma.oled.device",
]:
    sys.modules.setdefault(_mod, MagicMock())


@pytest.fixture(autouse=True)
def _no_real_wifi_checks(request, monkeypatch):
    """Tests run as if online, without asking the network or watching WiFi."""
    if request.node.name != "test_online_gives_up_on_a_stuck_lookup":
        monkeypatch.setattr("spotifactory.wifi.online", lambda limit=10.0: True)
    monkeypatch.setattr("spotifactory.wifi_watchdog.start", lambda: None)
