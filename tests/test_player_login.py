"""The box's player is Spotify Soloist: its API key and sign-in (player_login.py)
and the setup steps that ask for them (tasks/reauth/steps.py)."""
from __future__ import annotations

import stat
from unittest.mock import patch

import pytest

KEY = "spak_ABCdef0123456789-_x"

# A stand-in for the soloist binary: setup-api-key saves stdin to the data
# dir; `ctl status` exits as $FAKE_STATUS says (0 signed in, 3 not, 2 down).
FAKE = """#!/bin/sh
case "$1" in
  setup-api-key) cat > "$3/key"; [ "$(cat "$3/key")" = "spak_rejected0000" ] && exit 1; exit 0 ;;
  ctl) exit "${FAKE_STATUS:-0}" ;;
  --version) echo "soloist 2.0.0.24"; exit 0 ;;
esac
exit 1
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    from spotifactory import player_login
    binary = tmp_path / "soloist"
    binary.write_text(FAKE)
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(player_login, "SOLOIST", str(binary))
    monkeypatch.setattr(player_login, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(player_login, "KEY_MARKER", str(tmp_path / "cfg" / "soloist-key-set"))
    with patch("spotifactory.services.stop_player") as stop, \
         patch("spotifactory.services.restart_player") as restart:
        restart.stop = stop
        yield player_login, tmp_path, restart


def test_key_format():
    from spotifactory import player_login
    assert player_login.valid_key(KEY)
    assert player_login.valid_key(f"  {KEY}\n")
    for bad in ["", "spak_", "https://developer.spotify.com/x", "abc123456789", "spak_ has space"]:
        assert not player_login.valid_key(bad)


def test_saving_a_key_stores_it_through_stdin_and_restarts_the_player(box):
    player_login, tmp, restart = box
    assert not player_login.has_key()
    assert player_login.save_key(KEY)
    assert (tmp / "data" / "key").read_text().strip() == KEY
    assert player_login.has_key()
    restart.stop.assert_called_once()
    restart.assert_called_once()


def test_a_key_soloist_turns_down_is_not_marked_saved(box):
    player_login, _, restart = box
    assert not player_login.save_key("not a key")
    restart.stop.assert_not_called()                # not a key: the player is left alone
    assert not player_login.save_key("spak_rejected0000")
    assert not player_login.has_key()
    restart.stop.assert_called_once()               # stopped to free the data folder...
    restart.assert_called_once()                    # ...and started again with the old key


def test_the_player_is_stopped_while_the_key_is_saved(box):
    # The running player locks its data folder, so setup-api-key fails
    # ("cannot lock data directory") unless the player is stopped first.
    player_login, _, restart = box
    calls = []
    restart.stop.side_effect = lambda: calls.append("stop")
    restart.side_effect = lambda: calls.append("restart")
    real_run = player_login.subprocess.run

    def run(cmd, *a, **kw):
        if "setup-api-key" in cmd:
            calls.append("setup")
        return real_run(cmd, *a, **kw)
    with patch.object(player_login.subprocess, "run", side_effect=run):
        assert player_login.save_key(KEY)
    assert calls == ["stop", "setup", "restart"]


def test_what_the_player_still_needs(box, monkeypatch):
    player_login, _, _ = box
    assert player_login.needs_setup(settle_secs=0) == "key"
    player_login.save_key(KEY)
    monkeypatch.setenv("FAKE_STATUS", "3")
    assert player_login.needs_setup(settle_secs=0) == "sign_in"
    monkeypatch.setenv("FAKE_STATUS", "0")
    assert player_login.needs_setup(settle_secs=0) is None
    monkeypatch.setattr(player_login, "SOLOIST", "/nonexistent/soloist")
    assert player_login.needs_setup() is None       # not downloaded yet: nothing to ask


def test_key_step_saves_the_key_from_the_setup_page(box):
    player_login, _, _ = box
    from spotifactory.tasks.base import Continue, TaskContext
    from spotifactory.tasks.reauth.steps import SpeakerKeyStep
    ctx = TaskContext()
    ctx.data["key_session"] = ("https://relay.test", "abcd1234", "s" * 64)
    with patch("spotifactory.auth_server.poll_for_key", return_value={"key": KEY}) as poll:
        assert SpeakerKeyStep().run(ctx) == Continue()      # on to the pick
    assert poll.call_args.args[:3] == ("https://relay.test", "abcd1234", "s" * 64)
    assert player_login.has_key()


def test_key_step_on_its_own_registers_a_key_only_page(box, monkeypatch):
    player_login, _, _ = box
    from spotifactory.tasks.base import TaskContext
    from spotifactory.tasks.reauth.steps import SpeakerKeyStep
    monkeypatch.setenv("RELAY_URL", "https://relay.test/")
    step = SpeakerKeyStep()
    with patch("spotifactory.auth_server._post_register") as register, \
         patch("spotifactory.auth_server.poll_for_key", return_value={"keep": True}):
        step.run(TaskContext())
    args, kwargs = register.call_args
    assert args[0] == "https://relay.test" and args[2] is None
    assert kwargs["key"]["has_key"] is False and len(kwargs["key"]["secret"]) == 64
    assert step.session_url == f"https://relay.test/{args[1]}"
    assert not player_login.has_key()               # kept: nothing saved


def test_pick_step_waits_for_the_box_to_be_picked_in_spotify(box, monkeypatch):
    player_login, _, _ = box
    from spotifactory.tasks.base import TaskContext
    from spotifactory.tasks.reauth.steps import PickSpeakerStep
    player_login.save_key(KEY)
    monkeypatch.setenv("FAKE_STATUS", "3")
    step = PickSpeakerStep()
    with patch.object(player_login, "wait_for_sign_in", return_value=True) as wait, \
         patch.object(step, "show_for") as shown:
        step.run(TaskContext())
    wait.assert_called_once()
    shown.assert_called_once_with("Box can play now!", 2.0)
    monkeypatch.setenv("FAKE_STATUS", "0")            # already signed in: nothing to show
    with patch.object(player_login, "wait_for_sign_in") as wait:
        PickSpeakerStep().run(TaskContext())
    wait.assert_not_called()


def test_every_setup_flow_asks_for_the_key_then_the_pick():
    from spotifactory.tasks.music_source import UseSpotifyTask
    from spotifactory.tasks.reauth import FirstBootLoginTask, PlayerLoginTask, ReAuthTask
    from spotifactory.tasks.wifi_setup import WifiSetupTask
    for task in (ReAuthTask, UseSpotifyTask):          # from the menu: no pairing
        names = [n for n, _ in task.steps]
        assert names[-3:] == ["qr_auth", "speaker_key", "pick_speaker"], task
    # First-time setup pairs a speaker and the printer before the pick, so the
    # first song comes out of the new speaker.
    setup = ["speaker_key", "pair_speaker", "speaker_scan", "speaker_pair", "speaker_done",
             "pair_printer", "printer_find", "printer_pair", "printer_done", "pick_speaker"]
    for task in (FirstBootLoginTask, WifiSetupTask):
        names = [n for n, _ in task.steps]
        assert names[-11:] == ["qr_auth", *setup], task
    assert [n for n, _ in PlayerLoginTask.steps] == setup


def test_key_poll_sends_the_secret_and_returns_the_key():
    from spotifactory import auth_server
    seen = []

    class Resp:
        def read(self):
            return b'{"key": "%s"}' % KEY.encode()

    def fake_open(req, timeout):
        seen.append(req.get_header("X-key-secret"))
        return Resp()
    with patch("urllib.request.urlopen", side_effect=fake_open):
        assert auth_server.poll_for_key("https://r", "abcd1234", "sec", timeout=5) == {"key": KEY}
    assert seen == ["sec"]
