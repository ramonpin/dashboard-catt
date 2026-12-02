"""External data fetchers and parsers (Open-Meteo weather/air + REE PVPC)."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2

log = logging.getLogger("uvicorn.error")

MADRID_TZ = ZoneInfo("Europe/Madrid")
WEATHER_TTL = 600.0
AIR_TTL = 1800.0
PVPC_TTL = 1800.0
HTTP_HEADERS = {"User-Agent": "dashboard-catt/0.1"}

WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude=40.4168&longitude=-3.7038"
    "&current=temperature_2m,apparent_temperature,relative_humidity_2m,"
    "wind_speed_10m,weather_code,uv_index"
    "&hourly=temperature_2m,precipitation_probability,weather_code"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
    "uv_index_max,sunrise,sunset,weather_code"
    "&timezone=Europe%2FMadrid&forecast_days=4"
)

AIR_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality"
    "?latitude=40.4168&longitude=-3.7038"
    "&current=european_aqi,pm2_5,pm10,nitrogen_dioxide,"
    "alder_pollen,birch_pollen,grass_pollen,mugwort_pollen,olive_pollen,ragweed_pollen"
    "&timezone=Europe%2FMadrid"
)

POLLEN_FIELDS = {
    "grass_pollen": "gramineas",
    "olive_pollen": "olivo",
    "birch_pollen": "abedul",
    "alder_pollen": "aliso",
    "mugwort_pollen": "artemisa",
    "ragweed_pollen": "ambrosia",
}


def pvpc_url(date_str: str) -> str:
    """Build the REE PVPC endpoint URL for a given YYYY-MM-DD date."""
    return (
        "https://apidatos.ree.es/es/datos/mercados/precios-mercados-tiempo-real"
        f"?start_date={date_str}T00:00&end_date={date_str}T23:59&time_trunc=hour"
    )


def _opt_float(val: Any) -> float | None:
    return float(val) if val is not None else None


def parse_weather(data: dict[str, Any]) -> dict[str, Any]:
    """Parse Open-Meteo forecast JSON into current, hourly (+3..+12h), and 3-day daily."""
    cur = data["current"]
    daily = data["daily"]
    hourly = data.get("hourly") or {}

    hourly_slots: list[dict[str, Any]] = []
    h_times: list[str] = hourly.get("time") or []
    if h_times and cur.get("time"):
        cur_dt = datetime.fromisoformat(str(cur["time"])).replace(minute=0, second=0)
        time_idx = {ts: i for i, ts in enumerate(h_times)}
        h_temps = hourly.get("temperature_2m") or []
        h_codes = hourly.get("weather_code") or []
        h_rains = hourly.get("precipitation_probability") or []
        for offset in (3, 6, 9, 12):
            target = (cur_dt + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:%M")
            idx = time_idx.get(target)
            if idx is None:
                continue
            hourly_slots.append(
                {
                    "time": target[-5:],
                    "temp": h_temps[idx] if idx < len(h_temps) else None,
                    "code": h_codes[idx] if idx < len(h_codes) else None,
                    "rain_prob": h_rains[idx] if idx < len(h_rains) else None,
                }
            )

    daily_days: list[dict[str, Any]] = []
    d_dates: list[str] = daily.get("time") or []
    d_mins = daily.get("temperature_2m_min") or []
    d_maxs = daily.get("temperature_2m_max") or []
    d_codes = daily.get("weather_code") or []
    d_rains = daily.get("precipitation_probability_max") or []
    for idx in range(1, min(4, len(d_dates))):
        daily_days.append(
            {
                "date": d_dates[idx],
                "min": d_mins[idx] if idx < len(d_mins) else None,
                "max": d_maxs[idx] if idx < len(d_maxs) else None,
                "code": d_codes[idx] if idx < len(d_codes) else None,
                "rain_prob": d_rains[idx] if idx < len(d_rains) else None,
            }
        )

    sunrise_raw = (daily.get("sunrise") or [None])[0]
    sunset_raw = (daily.get("sunset") or [None])[0]
    rain_today = (daily.get("precipitation_probability_max") or [None])[0]
    uv_max_today = (daily.get("uv_index_max") or [None])[0]

    return {
        "temp": cur["temperature_2m"],
        "feels": cur["apparent_temperature"],
        "humidity": cur["relative_humidity_2m"],
        "wind": cur["wind_speed_10m"],
        "code": cur["weather_code"],
        "uv": _opt_float(cur.get("uv_index")),
        "max": daily["temperature_2m_max"][0],
        "min": daily["temperature_2m_min"][0],
        "uv_max": _opt_float(uv_max_today),
        "rain_prob": rain_today,
        "sunrise": str(sunrise_raw)[-5:] if sunrise_raw else None,
        "sunset": str(sunset_raw)[-5:] if sunset_raw else None,
        "hourly": hourly_slots,
        "daily": daily_days,
    }


def parse_air_quality(data: dict[str, Any]) -> dict[str, Any]:
    """Parse Open-Meteo Air Quality JSON into AQI, pollutants, and pollen levels."""
    cur = data["current"]
    pollen = {
        label: _opt_float(cur.get(field)) for field, label in POLLEN_FIELDS.items()
    }
    return {
        "aqi": cur.get("european_aqi"),
        "pm2_5": _opt_float(cur.get("pm2_5")),
        "pm10": _opt_float(cur.get("pm10")),
        "no2": _opt_float(cur.get("nitrogen_dioxide")),
        "pollen": pollen,
    }


def parse_pvpc(data: dict[str, Any], date_str: str) -> dict[str, Any]:
    """Parse REE apidatos PVPC response (EUR/MWh) into EUR/kWh hourly entries."""
    included = data["included"]
    series = next(
        (
            item
            for item in included
            if str(item.get("id")) == "1001" or item.get("type") == "PVPC"
        ),
        None,
    )
    if series is None:
        raise KeyError("PVPC series (1001) not found in REE payload")
    values = series["attributes"]["values"]
    if not values:
        raise ValueError("PVPC values list is empty")

    hours: list[dict[str, Any]] = []
    for entry in values:
        dt = datetime.fromisoformat(entry["datetime"]).astimezone(MADRID_TZ)
        hours.append(
            {
                "hour": dt.hour,
                "price": round(float(entry["value"]) / 1000.0, 4),
            }
        )
    return {"date": date_str, "hours": hours}


def pvpc_view(
    cached: dict[str, Any] | None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Compute current-hour and daily summary PVPC stats from cached hourly prices."""
    if not cached:
        return None
    hours: list[dict[str, Any]] = cached.get("hours") or []
    if not hours:
        return None

    now_madrid = (now or datetime.now(MADRID_TZ)).astimezone(MADRID_TZ)
    current_hour = now_madrid.hour
    today_str = now_madrid.strftime("%Y-%m-%d")

    current_price: float | None = None
    if cached.get("date") == today_str:
        match = next((h for h in hours if h["hour"] == current_hour), None)
        if match is not None:
            current_price = match["price"]

    min_entry = min(hours, key=lambda h: h["price"])
    max_entry = max(hours, key=lambda h: h["price"])
    avg_price = round(sum(float(h["price"]) for h in hours) / len(hours), 4)

    return {
        "date": cached["date"],
        "current": current_price,
        "current_hour": current_hour,
        "min": min_entry["price"],
        "min_hour": min_entry["hour"],
        "max": max_entry["price"],
        "max_hour": max_entry["hour"],
        "avg": avg_price,
        "hours": hours,
    }


def _seconds_until_next_midnight(now: datetime | None = None) -> float:
    now_madrid = (now or datetime.now(MADRID_TZ)).astimezone(MADRID_TZ)
    next_day = (now_madrid + timedelta(days=1)).replace(
        hour=0, minute=0, second=5, microsecond=0
    )
    return max(1.0, (next_day - now_madrid).total_seconds())


class ExternalDataStore:
    """Background cache for Madrid weather, air quality, and REE PVPC prices."""

    def __init__(self) -> None:
        self.weather: dict[str, Any] | None = None
        self.air: dict[str, Any] | None = None
        self._pvpc_raw: dict[str, Any] | None = None

    async def refresh_weather(self) -> None:
        """Fetch Madrid forecast from Open-Meteo; keep previous value on error."""
        try:
            async with httpx2.AsyncClient(timeout=10, headers=HTTP_HEADERS) as client:
                r = await client.get(WEATHER_URL)
                r.raise_for_status()
                self.weather = parse_weather(r.json())
        except (httpx2.HTTPError, KeyError, ValueError, IndexError) as exc:
            log.warning("Error actualizando el tiempo: %s", exc)

    async def refresh_air(self) -> None:
        """Fetch Madrid air quality and pollen from Open-Meteo; keep previous on error."""
        try:
            async with httpx2.AsyncClient(timeout=10, headers=HTTP_HEADERS) as client:
                r = await client.get(AIR_URL)
                r.raise_for_status()
                self.air = parse_air_quality(r.json())
        except (httpx2.HTTPError, KeyError, ValueError, IndexError) as exc:
            log.warning("Error actualizando calidad del aire: %s", exc)

    async def refresh_pvpc(self) -> None:
        """Fetch today's Spanish PVPC hourly prices from REE; keep previous on error."""
        today_str = datetime.now(MADRID_TZ).strftime("%Y-%m-%d")
        try:
            async with httpx2.AsyncClient(timeout=10, headers=HTTP_HEADERS) as client:
                r = await client.get(pvpc_url(today_str))
                r.raise_for_status()
                self._pvpc_raw = parse_pvpc(r.json(), today_str)
        except (httpx2.HTTPError, KeyError, ValueError, IndexError) as exc:
            log.warning("Error actualizando precios PVPC: %s", exc)

    async def weather_loop(self) -> None:
        while True:
            await self.refresh_weather()
            await asyncio.sleep(WEATHER_TTL)

    async def air_loop(self) -> None:
        while True:
            await self.refresh_air()
            await asyncio.sleep(AIR_TTL)

    async def pvpc_loop(self) -> None:
        while True:
            await self.refresh_pvpc()
            delay = min(PVPC_TTL, _seconds_until_next_midnight())
            await asyncio.sleep(delay)

    def snapshot(self) -> dict[str, Any]:
        """Return current external data ready to merge into WebSocket payloads."""
        return {
            "weather": self.weather,
            "air": self.air,
            "pvpc": pvpc_view(self._pvpc_raw),
        }
