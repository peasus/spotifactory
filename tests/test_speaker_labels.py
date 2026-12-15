from spotifactory.tasks.speaker import steps


def test_box_entry_names_connected_bluetooth_speaker():
    d = {"name": "Spotifactory", "is_active": True}
    assert steps._device_label(d, "Sonos Move") == "Spotifactory (Sonos Move) *"


def test_box_entry_without_speaker_says_bluetooth():
    assert steps._device_label({"name": "Spotifactory 2"}) == "Spotifactory 2 (Bluetooth)"


def test_other_speakers_unchanged():
    assert steps._device_label({"name": "Ceiling speakers"}, "Sonos Move") == "Ceiling speakers"


def test_menu_looks_up_connected_audio_device(monkeypatch):
    from spotifactory.hardware import bluetooth
    monkeypatch.setattr(bluetooth, "paired_devices", lambda: [
        {"mac": "A", "name": "Phone", "connected": True, "audio": False},
        {"mac": "B", "name": "Sonos Move", "connected": True, "audio": True},
    ])
    menu = steps._devices_menu([{"name": "Spotifactory"}, {"name": "Kitchen"}])
    labels = [i.label for i in menu.items]
    assert labels[:2] == ["Spotifactory (Sonos Move)", "Kitchen"]
