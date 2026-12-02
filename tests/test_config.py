"""Tests for configuration models and atomic JSON persistence."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from dashboard.config import Settings, default_config_path, load_settings, save_settings


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "settings.json"
    original = Settings(
        interval=5.0,
        units="F",
        rotation_enabled=False,
        rotation_seconds=30,
        active_page=2,
    )
    original.cards.air = False
    original.cards.disk = False

    save_settings(original, path)
    loaded = load_settings(path)

    assert loaded == original
    assert not list(path.parent.glob(".settings-*.tmp"))


def test_load_missing_and_corrupt_returns_defaults(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.json"
    assert load_settings(missing) == Settings()

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    assert load_settings(corrupt) == Settings()


def test_load_partial_legacy_json_uses_new_defaults(tmp_path: Path) -> None:
    legacy = tmp_path / "settings.json"
    legacy.write_text(
        '{"interval": 4, "units": "F", "cards": {"cpu": false, "mem": true}}',
        encoding="utf-8",
    )
    loaded = load_settings(legacy)

    assert loaded.interval == 4.0
    assert loaded.units == "F"
    assert loaded.rotation_enabled is True
    assert loaded.rotation_seconds == 15
    assert loaded.active_page == 0
    assert loaded.cards.cpu is False
    assert loaded.cards.mem is True
    assert loaded.cards.pvpc is True
    assert loaded.cards.disk is True
    assert loaded.cards.rss is True


def test_settings_validation_bounds() -> None:
    with pytest.raises(ValidationError):
        Settings(interval=0.5)
    with pytest.raises(ValidationError):
        Settings(rotation_seconds=2)
    with pytest.raises(ValidationError):
        Settings(active_page=4)


def test_default_config_path_respects_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DASHBOARD_CONFIG", str(tmp_path / "custom.json"))
    assert default_config_path() == tmp_path / "custom.json"

    monkeypatch.delenv("DASHBOARD_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert (
        default_config_path() == tmp_path / "xdg" / "dashboard-catt" / "settings.json"
    )
