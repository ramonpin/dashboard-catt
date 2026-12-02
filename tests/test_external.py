"""Tests for Open-Meteo weather/air quality and REE PVPC parsers."""

import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from dashboard.external import (
    parse_air_quality,
    parse_pvpc,
    parse_rss,
    parse_weather,
    pvpc_view,
)

MADRID_TZ = ZoneInfo("Europe/Madrid")


def test_parse_weather_extended() -> None:
    payload = {
        "current": {
            "time": "2026-12-02T11:15",
            "temperature_2m": 12.4,
            "apparent_temperature": 10.8,
            "relative_humidity_2m": 65,
            "wind_speed_10m": 9.2,
            "weather_code": 2,
            "uv_index": 3.1,
        },
        "hourly": {
            "time": [f"2026-12-02T{h:02d}:00" for h in range(24)]
            + [f"2026-12-03T{h:02d}:00" for h in range(6)],
            "temperature_2m": [10.0 + i * 0.5 for i in range(30)],
            "precipitation_probability": [i * 2 for i in range(30)],
            "weather_code": [2] * 30,
        },
        "daily": {
            "time": ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"],
            "temperature_2m_min": [4.0, 5.0, 6.0, 3.0],
            "temperature_2m_max": [14.0, 15.0, 16.0, 12.0],
            "precipitation_probability_max": [20, 45, 10, 5],
            "uv_index_max": [3.5, 4.0, 4.2, 3.0],
            "sunrise": ["2026-12-02T08:20"] * 4,
            "sunset": ["2026-12-02T17:48"] * 4,
            "weather_code": [2, 61, 1, 0],
        },
    }

    parsed = parse_weather(payload)
    assert parsed["temp"] == 12.4
    assert parsed["uv"] == 3.1
    assert parsed["rain_prob"] == 20
    assert parsed["sunrise"] == "08:20"
    assert parsed["sunset"] == "17:48"
    assert [slot["time"] for slot in parsed["hourly"]] == [
        "14:00",
        "17:00",
        "20:00",
        "23:00",
    ]
    assert len(parsed["daily"]) == 3
    assert parsed["daily"][0] == {
        "date": "2026-12-03",
        "min": 5.0,
        "max": 15.0,
        "code": 61,
        "rain_prob": 45,
    }


def test_parse_air_quality_with_nulls() -> None:
    payload = {
        "current": {
            "european_aqi": 42,
            "pm2_5": 18.2,
            "pm10": 24.5,
            "nitrogen_dioxide": 31.0,
            "grass_pollen": 12.0,
            "olive_pollen": None,
            "birch_pollen": 0.0,
            "alder_pollen": 0.0,
            "mugwort_pollen": None,
            "ragweed_pollen": 0.0,
        }
    }
    parsed = parse_air_quality(payload)
    assert parsed["aqi"] == 42
    assert parsed["pm2_5"] == 18.2
    assert parsed["pollen"]["gramineas"] == 12.0
    assert parsed["pollen"]["olivo"] is None


def test_parse_pvpc_and_dynamic_hour_and_dst() -> None:
    values = [
        {"value": 100.0 + h * 10, "datetime": f"2026-12-02T{h:02d}:00:00.000+01:00"}
        for h in range(24)
    ]
    payload = {
        "included": [
            {"id": "600", "type": "Precio mercado spot", "attributes": {"values": []}},
            {"id": "1001", "type": "PVPC", "attributes": {"values": values}},
        ]
    }

    parsed = parse_pvpc(payload, "2026-12-02")
    assert len(parsed["hours"]) == 24
    assert parsed["hours"][0] == {"hour": 0, "price": 0.1}
    assert parsed["hours"][23] == {"hour": 23, "price": 0.33}

    view_10 = pvpc_view(parsed, datetime(2026, 12, 2, 10, 45, tzinfo=MADRID_TZ))
    assert view_10 is not None
    assert view_10["current"] == 0.2
    assert view_10["current_hour"] == 10
    assert view_10["min"] == 0.1
    assert view_10["min_hour"] == 0
    assert view_10["max"] == 0.33
    assert view_10["max_hour"] == 23

    # Advancing to 11:00 updates current price without re-fetching
    view_11 = pvpc_view(parsed, datetime(2026, 12, 2, 11, 0, tzinfo=MADRID_TZ))
    assert view_11 is not None
    assert view_11["current"] == 0.21

    # Different day yields current=None
    view_next = pvpc_view(parsed, datetime(2026, 12, 3, 0, 1, tzinfo=MADRID_TZ))
    assert view_next is not None
    assert view_next["current"] is None

    # 23-hour DST spring-forward day (no 02:00)
    dst_values = [
        {"value": 150.0, "datetime": f"2026-03-29T{h:02d}:00:00.000+01:00"}
        for h in (0, 1)
    ] + [
        {"value": 180.0, "datetime": f"2026-03-29T{h:02d}:00:00.000+02:00"}
        for h in range(3, 24)
    ]
    dst_parsed = parse_pvpc(
        {
            "included": [
                {"id": "1001", "type": "PVPC", "attributes": {"values": dst_values}}
            ]
        },
        "2026-03-29",
    )
    assert len(dst_parsed["hours"]) == 23


def test_parse_pvpc_missing_series_raises() -> None:
    with pytest.raises(KeyError):
        parse_pvpc({"included": []}, "2026-12-02")


def test_parse_rss_items_limit_and_cleanup() -> None:
    xml_doc = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Dev Video Notes</title>
        <item>
          <title>Entrada &amp; Uno</title>
          <link>https://example.com/1</link>
          <pubDate>Wed, 02 Dec 2026 23:30:00 +0000</pubDate>
          <description>&lt;p&gt;Resumen &lt;b&gt;con HTML&lt;/b&gt;   y espacios.&lt;/p&gt;</description>
          <enclosure url="https://example.com/1.mp3" length="100" type="audio/mpeg" />
        </item>
        <item>
          <title>Entrada Dos</title>
          <link>https://example.com/2</link>
          <pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>
          <description>Sin audio.</description>
        </item>
        <item>
          <title>Entrada Tres</title>
          <description>Tercera.</description>
        </item>
        <item>
          <title>Entrada Cuatro</title>
          <description>Cuarta.</description>
        </item>
        <item>
          <title>Entrada Cinco</title>
          <description>No debería salir.</description>
        </item>
      </channel>
    </rss>"""

    parsed = parse_rss(xml_doc)
    assert parsed["title"] == "Dev Video Notes"
    assert len(parsed["items"]) == 4
    first = parsed["items"][0]
    assert first["title"] == "Entrada & Uno"
    assert first["summary"] == "Resumen con HTML y espacios."
    assert first["published"] == "2026-12-03"  # 23:30 UTC -> 00:30 CET
    assert first["has_audio"] is True
    assert parsed["items"][1]["has_audio"] is False
    assert parsed["items"][2]["published"] is None


def test_parse_rss_invalid_raises() -> None:
    with pytest.raises(ET.ParseError):
        parse_rss("<not-closed>")
    with pytest.raises(ValueError):
        parse_rss("<rss version='2.0'></rss>")
