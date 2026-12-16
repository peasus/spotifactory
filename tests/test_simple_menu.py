"""Spotify Simple boxes (gifts) never offer the Connect Spotify sign-in."""
from __future__ import annotations

import pytest


def _labels(menu="settings"):
    from spotifactory.menu.catalog import MENUS
    return [i.label for i in MENUS[menu].items if i.shown()]


@pytest.fixture
def simple(monkeypatch):
    monkeypatch.setenv("MUSIC_BACKEND", "soloist")
    monkeypatch.delenv("SPOTIFACTORY_ADVANCED", raising=False)


def test_simple_box_has_no_connect_spotify_or_music_source(simple):
    labels = _labels()
    assert "Connect Spotify" not in labels
    assert "Music Source" not in labels
    assert "Set Up Speaker" in labels


def test_advanced_flag_shows_music_source_on_a_simple_box(simple, monkeypatch):
    monkeypatch.setenv("SPOTIFACTORY_ADVANCED", "1")
    assert "Music Source" in _labels()


def test_full_spotify_box_keeps_connect_and_music_source(monkeypatch):
    monkeypatch.setenv("MUSIC_BACKEND", "spotify")
    labels = _labels()
    assert "Connect Spotify" in labels
    assert "Music Source" in labels
    assert "Set Up Speaker" not in labels


def test_set_up_speaker_skips_the_spotify_login_in_simple_mode(simple):
    from spotifactory.tasks.reauth.steps import QRAuthStep
    from spotifactory.tasks.base import Continue
    assert isinstance(QRAuthStep().run(ctx=None), Continue)


def test_new_boxes_start_in_simple_mode():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ("deploy/env.example", "deploy/provision.env.example"):
        lines = (root / name).read_text().splitlines()
        assert "MUSIC_BACKEND=soloist" in lines, name
