"""Integration tests for HTTP endpoints, persistence, and WebSocket payload."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dashboard import app as app_mod
from dashboard.config import Settings, load_settings


def test_settings_persistence_and_websocket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "settings.json"
    monkeypatch.setenv("DASHBOARD_CAST", "0")
    monkeypatch.setenv("DASHBOARD_CONFIG", str(cfg_path))

    async def noop_weather() -> None:
        app_mod.external.weather = {
            "temp": 14.0,
            "feels": 13.0,
            "humidity": 60,
            "wind": 8.0,
            "code": 1,
            "uv": 2.0,
            "max": 16.0,
            "min": 5.0,
            "uv_max": 3.0,
            "rain_prob": 10,
            "sunrise": "08:20",
            "sunset": "17:48",
            "hourly": [],
            "daily": [],
        }

    async def noop_air() -> None:
        app_mod.external.air = {
            "aqi": 25,
            "pm2_5": 8.0,
            "pm10": 14.0,
            "no2": 20.0,
            "pollen": {"gramineas": 0.0},
        }

    async def noop_pvpc() -> None:
        app_mod.external._pvpc_raw = None

    async def noop_rss() -> None:
        app_mod.external.rss = {
            "title": "Dev Video Notes",
            "items": [
                {
                    "title": "Post 1",
                    "summary": "Resumen 1",
                    "link": "https://example.com/1",
                    "published": "2026-12-02",
                    "has_audio": True,
                }
            ],
        }

    monkeypatch.setattr(app_mod.external, "refresh_weather", noop_weather)
    monkeypatch.setattr(app_mod.external, "refresh_air", noop_air)
    monkeypatch.setattr(app_mod.external, "refresh_pvpc", noop_pvpc)
    monkeypatch.setattr(app_mod.external, "refresh_rss", noop_rss)

    with TestClient(app_mod.app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/admin").status_code == 200

        r_get = client.get("/api/settings")
        assert r_get.status_code == 200
        assert r_get.json()["rotation_enabled"] is True

        updated = Settings(
            interval=5.0,
            units="F",
            rotation_enabled=False,
            rotation_seconds=25,
            active_page=3,
        )
        updated.cards.pvpc = False

        r_put = client.put("/api/settings", json=updated.model_dump())
        assert r_put.status_code == 200
        assert r_put.json()["units"] == "F"
        assert load_settings(cfg_path) == updated

        with client.websocket_connect("/ws") as ws:
            msg = ws.receive_json()

        for key in (
            "cpu",
            "cpu_per_core",
            "mem_percent",
            "mem_used",
            "mem_total",
            "temp",
            "disk",
            "net",
            "system",
            "history",
            "weather",
            "air",
            "pvpc",
            "rss",
            "settings",
        ):
            assert key in msg
        assert msg["settings"]["units"] == "F"
        assert msg["settings"]["active_page"] == 3
        assert msg["weather"]["temp"] == 14.0
        assert msg["air"]["aqi"] == 25
        assert msg["rss"]["title"] == "Dev Video Notes"

    # Re-opening app lifespan reloads persisted settings from disk
    with TestClient(app_mod.app) as client:
        reloaded = client.get("/api/settings").json()
        assert reloaded["units"] == "F"
        assert reloaded["rotation_enabled"] is False
        assert reloaded["cards"]["pvpc"] is False
