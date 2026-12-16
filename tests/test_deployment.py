"""Tests for startup.py and auth_server.py."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# startup._has_network
# ---------------------------------------------------------------------------

class TestHasNetwork:
    def test_true_when_connection_succeeds(self):
        from spotifactory.startup import _has_network
        with patch("socket.create_connection"):
            assert _has_network() is True

    def test_true_when_only_some_probes_work(self):
        """8.8.8.8 is blocked on some networks; any probe getting through counts."""
        from spotifactory.startup import _has_network
        with patch("socket.create_connection", side_effect=[OSError, OSError, MagicMock()]):
            assert _has_network() is True

    def test_false_on_oserror(self):
        from spotifactory.startup import _has_network
        with patch("socket.create_connection", side_effect=OSError):
            assert _has_network() is False


# ---------------------------------------------------------------------------
# startup._has_valid_token
# ---------------------------------------------------------------------------

class TestHasValidToken:
    def test_true_when_spotify_responds(self):
        from spotifactory.startup import _has_valid_token
        with patch("spotifactory.spotify.get_now_playing", return_value=None):
            assert _has_valid_token() is True

    def test_false_on_any_exception(self):
        from spotifactory.startup import _has_valid_token
        with patch("spotifactory.spotify.get_now_playing", side_effect=Exception("no auth")):
            assert _has_valid_token() is False


# ---------------------------------------------------------------------------
# startup.main() flow
# ---------------------------------------------------------------------------

class TestWaitForNetwork:
    def test_returns_true_once_network_comes_up(self):
        from spotifactory.startup import _wait_for_network
        with patch("spotifactory.startup._has_network", side_effect=[False, False, True]), \
             patch("spotifactory.startup.time.sleep") as mock_sleep:
            assert _wait_for_network(timeout=60) is True
        assert mock_sleep.call_count == 2

    def test_returns_false_after_timeout(self):
        from spotifactory.startup import _wait_for_network
        with patch("spotifactory.startup._has_network", return_value=False), \
             patch("spotifactory.startup.time.sleep"):
            assert _wait_for_network(timeout=0.0) is False


class TestBtReconnectLoop:
    class _Stop(Exception):
        pass

    def _run(self, sleeps, **bt):
        from spotifactory.startup import _bt_reconnect_loop
        side = [None] * (sleeps - 1) + [self._Stop()]
        with patch("spotifactory.hardware.bluetooth.is_connected", **bt["is_connected"]), \
             patch("spotifactory.hardware.bluetooth.reconnect"), \
             patch("spotifactory.hardware.bluetooth.set_bt_audio_output",
                   **bt["set_out"]) as set_out, \
             patch("spotifactory.hardware.bluetooth.move_sink_inputs") as move, \
             patch("spotifactory.startup.time.sleep", side_effect=side), \
             patch.dict("os.environ", {"SPOTIFACTORY_SPEAKER_MAC": "AA:BB:CC:DD:EE:FF"}), \
             pytest.raises(self._Stop):
            _bt_reconnect_loop()
        return set_out, move

    def test_routes_once_when_already_connected(self):
        # BlueZ auto-reconnected before the loop ran — audio must still be routed, once.
        set_out, move = self._run(
            3, is_connected={"return_value": True}, set_out={"return_value": True},
        )
        set_out.assert_called_once()
        move.assert_called_once()

    def test_retries_routing_until_pactl_succeeds(self):
        set_out, move = self._run(
            3, is_connected={"return_value": True}, set_out={"side_effect": [False, True]},
        )
        assert set_out.call_count == 2
        move.assert_called_once()


    def test_lets_go_of_a_forgotten_speaker(self):
        # Menu > Settings > Bluetooth Devices > Forget clears the setting; the loop stops reconnecting.
        from spotifactory.startup import _bt_reconnect_loop
        with patch("spotifactory.hardware.bluetooth.is_connected", return_value=False) as conn, \
             patch("spotifactory.hardware.bluetooth.reconnect") as reconnect, \
             patch("spotifactory.startup.time.sleep", side_effect=[None, self._Stop()]), \
             patch.dict("os.environ", {"SPOTIFACTORY_SPEAKER_MAC": ""}), \
             pytest.raises(self._Stop):
            _bt_reconnect_loop()
        conn.assert_not_called()
        reconnect.assert_not_called()


class TestSplash:
    def test_draws_full_screen_logo(self):
        from spotifactory.startup import _show_splash
        display = MagicMock()
        _show_splash(display)
        img = display.draw_image.call_args[0][2]
        assert display.draw_image.call_args[0][:2] == (0, 0)
        assert img.size == (128, 64) and img.mode == "1"
        display.update.assert_called_once()

    def test_missing_image_does_not_block_boot(self, tmp_path):
        from spotifactory.startup import _show_splash
        display = MagicMock()
        with patch("spotifactory.startup._SPLASH_PATH", tmp_path / "nope.png"):
            _show_splash(display)
        display.update.assert_not_called()

    def test_shown_before_network_check(self):
        from spotifactory import startup
        stack, _ = TestStartupMain._patches()
        with stack, patch("spotifactory.startup._show_splash") as splash:
            startup.main()
        splash.assert_called_once()


class TestEarlySplash:
    """spotifactory.splash: the logo drawn early in boot, before the app."""

    def test_draws_logo_and_leaves_it_on_screen(self, monkeypatch):
        from spotifactory import splash
        monkeypatch.delenv("SPOTIFACTORY_PLATFORM", raising=False)
        display = MagicMock()
        with patch("os.path.exists", return_value=True), \
             patch("spotifactory.display.sh1106.DisplaySH1106", return_value=display), \
             patch("spotifactory.startup._show_splash") as show:
            splash.main()
        show.assert_called_once_with(display)
        assert display.device.persist is True

    def test_skips_other_platforms(self, monkeypatch):
        from spotifactory import splash
        monkeypatch.setenv("SPOTIFACTORY_PLATFORM", "pi")
        with patch("spotifactory.startup._show_splash") as show:
            splash.main()
        show.assert_not_called()

    def test_gives_up_without_the_i2c_bus(self, monkeypatch):
        from spotifactory import splash
        monkeypatch.delenv("SPOTIFACTORY_PLATFORM", raising=False)
        monkeypatch.setattr(splash, "_I2C_WAIT_SECS", 0.0)
        with patch("os.path.exists", return_value=False), \
             patch("spotifactory.startup._show_splash") as show:
            splash.main()
        show.assert_not_called()

    def test_unit_runs_before_the_network(self):
        unit = (Path(__file__).parent.parent / "deploy" / "spotifactory-splash.service").read_text()
        assert "DefaultDependencies=no" in unit
        assert "After=network" not in unit and "Wants=network" not in unit
        assert "-m spotifactory.splash" in unit


class TestStartupMain:
    """Integration-style tests for the startup sequencing logic.

    The display and platform launcher are stubbed so main() returns instead of
    entering the real hardware loop; no BT speaker MAC so no reconnect thread.
    """

    @staticmethod
    def _patches(network_up=True, token_valid=True):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch.dict("os.environ", {"SPOTIFACTORY_SPEAKER_MAC": ""}))
        stack.enter_context(patch("dotenv.load_dotenv"))
        s = "spotifactory.startup"
        stack.enter_context(patch(f"{s}._make_display", return_value=MagicMock()))
        stack.enter_context(patch(f"{s}._wait_for_network", return_value=network_up))
        stack.enter_context(patch(f"{s}._has_valid_token", return_value=token_valid))
        stack.enter_context(patch(f"{s}._SPLASH_SECS", 0.0))
        mocks = {
            "run_platform": stack.enter_context(patch("spotifactory.startup._run_platform")),
            "auth": stack.enter_context(patch("spotifactory.auth_server.run_pkce_auth")),
            "subprocess": stack.enter_context(patch("subprocess.run")),
            "services": stack.enter_context(patch("spotifactory.services.apply")),
        }
        return stack, mocks

    def test_runs_platform_when_network_and_token_present(self):
        from spotifactory import startup
        stack, m = self._patches()
        with stack:
            startup.main()
        m["run_platform"].assert_called_once()
        m["auth"].assert_not_called()
        m["subprocess"].assert_not_called()

    def test_opens_on_wifi_setup_when_offline(self):
        """Offline: the app starts on WiFi setup instead of blocking (or
        exiting and restarting forever), so Menu works."""
        from spotifactory import startup
        from spotifactory.tasks.wifi_setup import WifiSetupTask
        stack, m = self._patches(network_up=False)
        with stack:
            startup.main()
        m["run_platform"].assert_called_once_with(ANY, WifiSetupTask)
        m["subprocess"].assert_not_called()

    def test_wifi_setup_leaves_to_the_menu(self):
        from spotifactory.tasks.wifi_setup import WifiSetupTask
        assert WifiSetupTask.cancel_to_menu is True

    def test_opens_on_the_login_when_no_token(self):
        """No login: the app starts anyway, on the login screen, instead of
        waiting in startup where no button works."""
        from spotifactory import startup
        from spotifactory.tasks.reauth import FirstBootLoginTask
        stack, m = self._patches(token_valid=False)
        with stack:
            startup.main()
        m["auth"].assert_not_called()
        m["run_platform"].assert_called_once_with(ANY, FirstBootLoginTask)

    def test_music_assistant_mode_needs_no_spotify_login(self):
        from spotifactory import startup
        stack, m = self._patches(token_valid=False)
        with stack, patch.dict("os.environ", {"MUSIC_BACKEND": "music_assistant"}), \
             patch("spotifactory.music_assistant.has_login", return_value=True):
            startup.main()
        m["services"].assert_called_once_with("music_assistant")
        m["run_platform"].assert_called_once_with(ANY, None)

    def test_skips_auth_when_token_present(self):
        from spotifactory import startup
        stack, m = self._patches(token_valid=True)
        with stack:
            startup.main()
        m["auth"].assert_not_called()
        m["run_platform"].assert_called_once_with(ANY, None)


# ---------------------------------------------------------------------------
# auth_server — PKCE relay flow
# ---------------------------------------------------------------------------

class TestPkceAuth:
    """Tests for auth_server.run_pkce_auth and its helpers."""

    _ENV = {"RELAY_URL": "https://relay.test", "SPOTIPY_CLIENT_ID": "cid"}

    def _make_mock_pkce(self):
        m = MagicMock()
        m.get_authorize_url.return_value = "https://accounts.spotify.com/authorize?x=1"
        return m

    def test_happy_path_returns_true(self):
        import spotifactory.auth_server as mod
        mock_pkce = self._make_mock_pkce()
        with patch.dict("os.environ", self._ENV), \
             patch("spotipy.oauth2.SpotifyPKCE", return_value=mock_pkce), \
             patch.object(mod, "_post_register"), \
             patch.object(mod, "_poll_for_code", return_value="mycode"):
            result = mod.run_pkce_auth()
        assert result is True
        mock_pkce.get_access_token.assert_called_once_with("mycode", check_cache=False)

    def test_on_session_ready_receives_session_url(self):
        import spotifactory.auth_server as mod
        mock_pkce = self._make_mock_pkce()
        received: list[str] = []
        with patch.dict("os.environ", self._ENV), \
             patch("spotipy.oauth2.SpotifyPKCE", return_value=mock_pkce), \
             patch.object(mod, "_post_register"), \
             patch.object(mod, "_poll_for_code", return_value="code"):
            mod.run_pkce_auth(on_session_ready=received.append)
        assert len(received) == 1
        assert received[0].startswith("https://relay.test/")
        assert len(received[0]) == len("https://relay.test/") + 8  # 8-char hex session id

    def test_returns_false_when_poll_times_out(self):
        import spotifactory.auth_server as mod
        mock_pkce = self._make_mock_pkce()
        with patch.dict("os.environ", self._ENV), \
             patch("spotipy.oauth2.SpotifyPKCE", return_value=mock_pkce), \
             patch.object(mod, "_post_register"), \
             patch.object(mod, "_poll_for_code", return_value=None):
            result = mod.run_pkce_auth()
        assert result is False
        mock_pkce.get_access_token.assert_not_called()

    def test_poll_retries_on_404_then_returns_code(self):
        import spotifactory.auth_server as mod
        call_n = [0]
        responses: list = [
            urllib.error.HTTPError("url", 404, "Not Found", {}, None),
            urllib.error.HTTPError("url", 404, "Not Found", {}, None),
        ]

        def fake_urlopen(req, **kw):
            n = call_n[0]
            call_n[0] += 1
            if n < len(responses):
                raise responses[n]
            m = MagicMock()
            m.read.return_value = json.dumps({"code": "abc123"}).encode()
            return m

        with patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             patch("time.sleep"):
            code = mod._poll_for_code("https://relay.test", "sess01", timeout=10)
        assert code == "abc123"

    def test_poll_returns_none_after_timeout(self):
        import spotifactory.auth_server as mod
        with patch("urllib.request.urlopen",
                   side_effect=urllib.error.HTTPError("url", 404, "", {}, None)), \
             patch("time.sleep"):
            # timeout=0.0 → deadline is already past on first check
            code = mod._poll_for_code("https://relay.test", "sess02", timeout=0.0)
        assert code is None


def test_sudo_rule_covers_every_power_action():
    """The Reboot/Shutdown menu items run `sudo -n systemctl <verb>`; each verb
    must be in the passwordless rule, or the item silently does nothing."""
    from spotifactory.runner import _POWER
    rule = (Path(__file__).parent.parent / "deploy" / "sudoers.sh").read_text()
    for verb, *_ in _POWER.values():
        assert f'"/usr/bin/systemctl {verb}"' in rule, verb
    assert '"/usr/bin/systemctl start spotifactory-update"' in rule      # Check for Updates


def test_setup_and_updates_share_the_system_steps():
    """setup.sh and every auto-update run upgrade.sh, which installs all the
    units and the sudo rule, so boxes in the field get changes to them too."""
    deploy = Path(__file__).parent.parent / "deploy"
    assert "deploy/upgrade.sh" in (deploy / "setup.sh").read_text()
    assert "deploy/upgrade.sh" in (deploy / "update.sh").read_text()
    upgrade = (deploy / "upgrade.sh").read_text()
    for unit in ("spotifactory.service", "spotifactory-splash.service",
                 "spotifactory-update.service", "spotifactory-update.timer"):
        assert unit in upgrade and (deploy / unit).exists(), unit
    assert "deploy/sudoers.sh" in upgrade
    assert "deploy/update.sh" in (deploy / "spotifactory-update.service").read_text()


def test_provisioning_file_fills_env(tmp_path):
    """setup.sh merges deploy/provision.env into .env: placeholders and
    commented examples are replaced in place, new keys appended, blanks ignored."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "apply_env", Path(__file__).parent.parent / "deploy" / "apply_env.py")
    apply_env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(apply_env)

    env = tmp_path / ".env"
    env.write_text("# Spotify\nSPOTIPY_CLIENT_ID=your_client_id_here\n"
                   "RELAY_URL=https://old.example\n# NFC_PORT=tty:USB0\nKEEP=me\n")
    prov = tmp_path / "provision.env"
    prov.write_text("# mine\nSPOTIPY_CLIENT_ID=abc123\nRELAY_URL=\nNFC_PORT=tty:USB1\nNEW_KEY=x=y\n")
    apply_env.main(str(prov), str(env))
    lines = env.read_text().splitlines()
    assert "SPOTIPY_CLIENT_ID=abc123" in lines
    assert "RELAY_URL=https://old.example" in lines        # blank in provision: untouched
    assert "NFC_PORT=tty:USB1" in lines and "# NFC_PORT=tty:USB0" not in lines
    assert "KEEP=me" in lines and "# Spotify" in lines
    assert lines[-1] == "NEW_KEY=x=y"


class TestPollForCode:
    def test_keeps_polling_through_network_blips(self):
        """DNS isn't always ready right after joining WiFi: a failed poll
        must not end the login screen."""
        import io
        import urllib.error
        from spotifactory import auth_server as mod
        ok = MagicMock()
        ok.read.return_value = b'{"code": "abc"}'
        with patch("urllib.request.urlopen",
                   side_effect=[urllib.error.URLError("Temporary failure in name resolution"),
                                ConnectionResetError(), ok]), \
             patch("time.sleep"):
            assert mod._poll_for_code("https://relay", "s1", timeout=60) == "abc"


def test_owntone_cannot_hold_up_a_reboot():
    """OwnTone once took systemd's full 90 s to stop during a menu reboot, so
    the box looked off; upgrade.sh caps its stop time."""
    root = Path(__file__).parent.parent / "deploy"
    assert "TimeoutStopSec=5" in (root / "owntone-stop.conf").read_text()
    assert "owntone.service.d/spotifactory-stop.conf" in (root / "upgrade.sh").read_text()
