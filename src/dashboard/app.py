"""Dashboard server: system metrics, Madrid environment data, and PVPC over WebSocket."""

import asyncio
import contextlib
import os
import signal
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from dashboard.cast import cast_when_ready, config_from_env, stop_cast
from dashboard.config import Settings, default_config_path, load_settings, save_settings
from dashboard.external import ExternalDataStore
from dashboard.metrics import MetricsCollector

STATIC = Path(__file__).parent / "static"

config_path: Path = default_config_path()
settings: Settings = load_settings(config_path)
collector = MetricsCollector()
external = ExternalDataStore()

_latest_metrics: dict[str, Any] | None = None
_settings_changed = asyncio.Event()
_clients: set[asyncio.Event] = set()


def _notify_clients() -> None:
    for event in list(_clients):
        event.set()


async def metrics_loop() -> None:
    """Sample system metrics on a single cadence and notify all WebSocket clients."""
    global _latest_metrics
    while True:
        _latest_metrics = await asyncio.to_thread(collector.collect)
        _notify_clients()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(_settings_changed.wait(), settings.interval)
        _settings_changed.clear()


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    global config_path, settings, _latest_metrics
    config_path = default_config_path()
    settings = load_settings(config_path)
    _settings_changed.clear()

    await asyncio.to_thread(collector.calibrate)
    _latest_metrics = await asyncio.to_thread(collector.collect)

    bg_tasks = [
        asyncio.create_task(metrics_loop()),
        asyncio.create_task(external.weather_loop()),
        asyncio.create_task(external.air_loop()),
        asyncio.create_task(external.pvpc_loop()),
        asyncio.create_task(external.rss_loop()),
    ]
    do_cast, port, device = config_from_env()
    cast = asyncio.create_task(cast_when_ready(port, device)) if do_cast else None
    try:
        yield
    finally:
        for task in bg_tasks:
            task.cancel()
        for task in bg_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if cast is not None:
            if cast.done() and not cast.cancelled() and cast.result():
                await stop_cast(device)
            else:
                cast.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cast


app = FastAPI(title="dashboard-catt", lifespan=lifespan)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/admin", include_in_schema=False)
async def admin() -> FileResponse:
    """Admin page (not linked from the dashboard)."""
    return FileResponse(STATIC / "admin.html")


@app.get("/api/settings", include_in_schema=False)
async def get_settings() -> Settings:
    return settings


@app.put("/api/settings", include_in_schema=False)
async def put_settings(new: Settings) -> Settings:
    global settings
    settings = new
    save_settings(settings, config_path)
    _settings_changed.set()
    _notify_clients()
    return settings


@app.post("/api/shutdown", include_in_schema=False)
async def shutdown() -> dict[str, str]:
    """Clean shutdown: uvicorn runs its shutdown (including `catt stop`) on SIGINT."""
    asyncio.get_running_loop().call_later(
        0.5, os.kill, os.getpid(), signal.SIGINT
    )  # leaves time to send the response
    return {"status": "shutting down"}


@app.websocket("/ws")
async def ws(websocket: WebSocket) -> None:
    global _latest_metrics
    await websocket.accept()
    client_event = asyncio.Event()
    _clients.add(client_event)
    try:
        while True:
            if _latest_metrics is None:
                _latest_metrics = await asyncio.to_thread(collector.collect)
            payload = {
                **_latest_metrics,
                **external.snapshot(),
                "settings": settings.model_dump(),
            }
            await websocket.send_json(payload)
            await client_event.wait()
            client_event.clear()
    except WebSocketDisconnect, RuntimeError:
        pass
    finally:
        _clients.discard(client_event)
