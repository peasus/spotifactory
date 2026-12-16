"""Pair Speaker and Pair Printer: on their own, and in first-time setup."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from spotifactory.tasks.base import Cancel, Continue, Done, PushMenu, TaskContext

JBL = {"mac": "AA:BB:CC:DD:EE:FF", "name": "JBL Flip 5", "audio": True}
TV = {"mac": "11:22:33:44:55:66", "name": "Living Room TV", "audio": False}
PHONE = {"mac": "22:33:44:55:66:77", "name": "Dana's iPhone", "audio": False}
INSTAX_BLE = {"mac": "FA:AB:BC:18:6F:4F", "name": "INSTAX-12345678(IOS)", "audio": False}

BT = "spotifactory.hardware.bluetooth."


@pytest.fixture
def env(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("")
    monkeypatch.setattr("spotifactory.settings.env_path", lambda: str(env_file))
    monkeypatch.delenv("SPOTIFACTORY_SPEAKER_MAC", raising=False)
    monkeypatch.delenv("INSTAX_BT_ADDRESS", raising=False)
    monkeypatch.setattr("spotifactory.tasks.base.time.sleep", lambda s: None)
    return monkeypatch


def _ctx(guided=False, **data):
    ctx = TaskContext(dry_run=False, data=dict(data))
    if guided:
        ctx.data["guided_setup"] = True
    return ctx


# --- telling speakers apart -------------------------------------------------

@pytest.mark.parametrize("info,audio", [
    ("Icon: audio-card\n", True),
    ("Icon: audio-headphones\n", True),
    ("UUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)\n", True),
    ("Class: 0x00240414\n", True),        # A/V loudspeaker
    ("Class: 0x0024043c\n", False),       # A/V television
    ("Class: 0x005a020c\nIcon: phone\n", False),
    ("", False),
])
def test_is_audio_info(info, audio):
    from spotifactory.hardware.bluetooth import is_audio_info
    assert is_audio_info("Device AA\n\t" + info.replace("\n", "\n\t")) is audio


# --- Pair Speaker -----------------------------------------------------------

def test_speaker_intro_says_what_to_do(env):
    from spotifactory.tasks.bluetooth.pairing import SpeakerIntroStep
    out = SpeakerIntroStep().run(_ctx())
    assert isinstance(out, PushMenu)
    assert out.menu.title == "Pair Speaker"
    assert "blinks" in out.menu.subtitle
    assert [i.label for i in out.menu.items] == ["Find my speaker", "Back"]
    assert out.on_confirm == Continue("speaker_scan")
    assert all(len(line) <= 21 for line in out.menu.subtitle.split("\n"))


def test_speaker_list_has_only_speakers(env):
    from spotifactory.tasks.bluetooth.pairing import SpeakerScanStep
    with patch(BT + "scan_devices", return_value=[TV, JBL, INSTAX_BLE, PHONE]) as scan:
        out = SpeakerScanStep().run(_ctx())
    assert scan.call_args.kwargs["details"] is True
    labels = [i.label for i in out.menu.items]
    assert labels == ["JBL Flip 5", "Not listed? All (2)", "Search again", "Back"]
    assert out.on_confirm == Continue("speaker_pair")


def test_no_speakers_found_says_so_and_offers_the_rest(env):
    from spotifactory.tasks.bluetooth.pairing import SpeakerPairStep, SpeakerScanStep
    ctx = _ctx()
    with patch(BT + "scan_devices", return_value=[TV]):
        out = SpeakerScanStep().run(ctx)
    assert out.menu.subtitle == "No speakers found"
    ctx.data["selected"] = out.menu.items[0].data          # Not listed? All (1)
    every = SpeakerPairStep().run(ctx)
    assert [i.label for i in every.menu.items] == ["Living Room TV", "Back"]
    ctx.data["selected"] = out.menu.items[1].data          # Search again
    assert SpeakerPairStep().run(ctx) == Continue("speaker_scan")


def test_pairing_a_speaker_saves_and_routes_it(env):
    import os

    from spotifactory.tasks.bluetooth.pairing import SpeakerPairStep
    ctx = _ctx(selected=JBL)
    with patch(BT + "pair_and_configure") as pair, patch(BT + "set_bt_audio_output") as out, \
         patch(BT + "move_sink_inputs"):
        assert SpeakerPairStep().run(ctx) == Continue("speaker_done")
    pair.assert_called_once_with(JBL["mac"])
    out.assert_called_once_with(JBL["mac"])
    assert os.environ["SPOTIFACTORY_SPEAKER_MAC"] == JBL["mac"]
    assert ctx.data["pair_result"] == "paired"


def test_a_failed_pairing_goes_back_to_the_instructions(env):
    from spotifactory.tasks.bluetooth.pairing import SpeakerPairStep
    with patch(BT + "pair_and_configure", side_effect=RuntimeError("Pair failed")):
        assert SpeakerPairStep().run(_ctx(selected=JBL)) == Continue("pair_speaker")


# --- Pair Printer -----------------------------------------------------------

def test_printer_is_found_and_paired_with_no_list(env):
    import os

    from spotifactory.tasks.bluetooth.pairing import PrinterFindStep, PrinterPairStep
    ctx = _ctx()
    with patch(BT + "scan_devices", return_value=[JBL, INSTAX_BLE]) as scan:
        assert PrinterFindStep().run(ctx) == Continue("printer_pair")
    until = scan.call_args.kwargs["until"]
    assert until("INSTAX-12345678(IOS)") and not until("JBL Flip 5")
    with patch(BT + "pair_and_configure") as pair:
        assert PrinterPairStep().run(ctx) == Continue("printer_done")
    pair.assert_called_once_with("88:B4:36:18:6F:4F", connect=False)
    assert os.environ["INSTAX_BT_ADDRESS"] == "88:B4:36:18:6F:4F"


def test_two_printers_are_listed(env):
    from spotifactory.tasks.bluetooth.pairing import PrinterFindStep
    other = {"mac": "FA:AB:BC:00:00:01", "name": "INSTAX-99999999(IOS)"}
    with patch(BT + "scan_devices", return_value=[INSTAX_BLE, other]):
        out = PrinterFindStep().run(_ctx(guided=True))
    assert [i.label for i in out.menu.items][-1] == "Skip"
    assert len(out.menu.items) == 3


def test_no_printer_goes_back_to_turn_it_on(env):
    from spotifactory.tasks.bluetooth.pairing import PrinterFindStep
    with patch(BT + "scan_devices", return_value=[JBL]):
        assert PrinterFindStep().run(_ctx()) == Continue("pair_printer")


# --- On their own, and in setup ---------------------------------------------

def test_on_their_own_paired_goes_home_back_goes_to_the_menu():
    from spotifactory.tasks.bluetooth import PairPrinterTask, PairSpeakerTask
    for task in (PairSpeakerTask, PairPrinterTask):
        assert task.cancel_to_menu
        finish = task.steps[-1][1]
        assert finish().run(_ctx(pair_result="paired")) == Done()
        assert finish().run(_ctx()) == Cancel()


def test_setup_says_skip_and_moves_on(env):
    from spotifactory.tasks.bluetooth.pairing import PrinterIntroStep, SpeakerIntroStep
    with patch(BT + "paired_devices", return_value=[]):
        out = SpeakerIntroStep().run(_ctx(guided=True))
        assert [i.label for i in out.menu.items] == ["Find my speaker", "Skip"]
        assert out.on_cancel == Continue("speaker_done")
        out = PrinterIntroStep().run(_ctx(guided=True))
        assert [i.label for i in out.menu.items] == ["Find my printer", "Skip"]


def test_setup_skips_what_the_box_already_has(env):
    from spotifactory.tasks.bluetooth.pairing import PrinterIntroStep, SpeakerIntroStep
    env.setenv("SPOTIFACTORY_SPEAKER_MAC", JBL["mac"])
    env.setenv("INSTAX_BT_ADDRESS", "88:B4:36:18:6F:4F")
    assert SpeakerIntroStep().run(_ctx(guided=True)) == Continue("speaker_done")
    assert PrinterIntroStep().run(_ctx(guided=True)) == Continue("printer_done")
    # From the menu it always asks: a second speaker, or pairing again.
    assert isinstance(SpeakerIntroStep().run(_ctx()), PushMenu)


def test_setup_tasks_mark_themselves_guided():
    from spotifactory.tasks.reauth import FirstBootLoginTask, PlayerLoginTask, ReAuthTask
    from spotifactory.tasks.wifi_setup import WifiSetupTask
    for task in (FirstBootLoginTask, PlayerLoginTask, WifiSetupTask):
        assert task(TaskContext()).ctx.data.get("guided_setup") is True
    assert not ReAuthTask(TaskContext()).ctx.data.get("guided_setup")


# --- The menu -----------------------------------------------------------------

def test_main_menu_is_the_everyday_things():
    from spotifactory.menu.catalog import MENUS
    main = [i.label for i in MENUS["main"].items]
    assert main == ["Print Album", "Print Playlist", "Choose Speaker",
                    "Pair Speaker", "Pair Printer", "Settings"]
    settings = [i.label for i in MENUS["settings"].items]
    for label in ("Film Left", "Speaker Types", "WiFi Setup", "Bluetooth Devices",
                  "Check for Updates", "Write Tag", "Power", "Back"):
        assert label in settings
    assert "Scan Tag" not in main + settings


def test_two_line_subtitle_draws_both_lines_above_the_choices():
    from unittest.mock import MagicMock

    from spotifactory.menu.navigation import NavStack
    from spotifactory.runner import Runner
    from spotifactory.tasks.bluetooth.pairing import speaker_intro_menu
    r = Runner.__new__(Runner)
    r.display = MagicMock()
    r.nav = NavStack(speaker_intro_menu())
    Runner._render_menu(r)
    ys = [(c.args[1], c.args[2]) for c in r.display.draw_text.call_args_list]
    assert ys == [(0, "Pair Speaker"), (11, "Hold speaker's BT"), (22, "button till it blinks"),
                  (35, "Find my speaker"), (47, "Back")]
