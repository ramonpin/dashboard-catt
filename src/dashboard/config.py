"""Dashboard configuration models and atomic JSON persistence."""

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

log = logging.getLogger("uvicorn.error")


class Cards(BaseModel):
    """Visibility flags for each dashboard card."""

    cpu: bool = True
    mem: bool = True
    temp: bool = True
    system: bool = True
    disk: bool = True
    net: bool = True
    weather: bool = True
    air: bool = True
    pvpc: bool = True
    rss: bool = True


class Settings(BaseModel):
    """Display settings that can be changed from the admin page."""

    interval: float = Field(default=2.0, ge=1, le=60)
    units: Literal["C", "F"] = "C"
    rotation_enabled: bool = True
    rotation_seconds: int = Field(default=15, ge=5, le=120)
    active_page: int = Field(default=0, ge=0, le=3)
    cards: Cards = Field(default_factory=Cards)


def default_config_path() -> Path:
    """Return the settings file path from DASHBOARD_CONFIG or XDG config dir."""
    if override := os.environ.get("DASHBOARD_CONFIG"):
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "dashboard-catt" / "settings.json"


def load_settings(path: Path) -> Settings:
    """Load settings from JSON; fall back to defaults if missing or invalid."""
    if not path.exists():
        return Settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Settings.model_validate(raw)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        log.warning("No se pudo cargar %s (%s); usando valores por defecto", path, exc)
        return Settings()


def save_settings(settings: Settings, path: Path) -> None:
    """Atomically write settings to disk as formatted JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = settings.model_dump_json(indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=".settings-",
            suffix=".tmp",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
