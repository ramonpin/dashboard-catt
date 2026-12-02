"""System metrics collector with I/O rates, top processes, and history."""

import os
import time
from collections import deque
from typing import Any

import psutil

from dashboard.cast import lan_ip

IP_REFRESH_INTERVAL = 60.0


def cpu_temperature() -> float | None:
    """Return the CPU temperature in °C, if sensors are available."""
    try:
        sensors = psutil.sensors_temperatures()
    except AttributeError:
        return None
    for name in ("coretemp", "k10temp", "cpu_thermal", "zenpower", "acpitz"):
        if sensors.get(name):
            return sensors[name][0].current
    for entries in sensors.values():
        if entries:
            return entries[0].current
    return None


def _top_processes(num_cpus: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return top 3 processes by normalized CPU% and memory%."""
    procs: list[dict[str, Any]] = []
    divisor = max(1, num_cpus)
    for proc in psutil.process_iter(["name", "cpu_percent", "memory_percent"]):
        try:
            info = proc.info
        except psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess:
            continue
        name = info.get("name")
        cpu_raw = info.get("cpu_percent")
        mem_raw = info.get("memory_percent")
        if not name or cpu_raw is None or mem_raw is None:
            continue
        procs.append(
            {
                "name": str(name),
                "cpu": round(max(0.0, float(cpu_raw) / divisor), 1),
                "mem": round(max(0.0, float(mem_raw)), 1),
            }
        )
    top_cpu = sorted(procs, key=lambda p: p["cpu"], reverse=True)[:3]
    top_mem = sorted(procs, key=lambda p: p["mem"], reverse=True)[:3]
    return top_cpu, top_mem


def _read_disk_io() -> tuple[int, int] | None:
    try:
        io = psutil.disk_io_counters()
    except OSError:
        return None
    if io is None:
        return None
    return (int(io.read_bytes), int(io.write_bytes))


def _read_net_io() -> tuple[int, int] | None:
    try:
        nio = psutil.net_io_counters()
    except OSError:
        return None
    if nio is None:
        return None
    return (int(nio.bytes_recv), int(nio.bytes_sent))


def _delta_rate(
    curr: tuple[int, int] | None,
    prev: tuple[int, int] | None,
    dt: float,
) -> tuple[float | None, float | None]:
    if curr is None:
        return (None, None)
    if prev is None or dt <= 0:
        return (0.0, 0.0)
    return (
        round(max(0.0, (curr[0] - prev[0]) / dt), 1),
        round(max(0.0, (curr[1] - prev[1]) / dt), 1),
    )


def _system_load() -> list[float] | None:
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except AttributeError, OSError:
        return None


class MetricsCollector:
    """Collects local system metrics and maintains rolling sparkline buffers."""

    def __init__(self, history_size: int = 60, disk_path: str = "/") -> None:
        self._disk_path = disk_path
        self._last_ts: float | None = None
        self._last_disk_io: tuple[int, int] | None = None
        self._last_net_io: tuple[int, int] | None = None
        self._history_cpu: deque[float] = deque(maxlen=history_size)
        self._history_mem: deque[float] = deque(maxlen=history_size)
        self._history_temp: deque[float | None] = deque(maxlen=history_size)
        self._lan_ip: str = "127.0.0.1"
        self._ip_ts: float = 0.0

    def _get_ip(self, now: float) -> str:
        if now - self._ip_ts >= IP_REFRESH_INTERVAL or self._ip_ts == 0.0:
            self._lan_ip = lan_ip()
            self._ip_ts = now
        return self._lan_ip

    def calibrate(self) -> None:
        """Prime psutil percentage and delta counters before first sample."""
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)
        for proc in psutil.process_iter(["cpu_percent"]):
            try:
                _ = proc.info
            except psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess:
                continue
        self._last_disk_io = _read_disk_io()
        self._last_net_io = _read_net_io()
        now = time.monotonic()
        self._last_ts = now
        self._get_ip(now)

    def collect(self) -> dict[str, Any]:
        """Collect a single sample of all system metrics and update history."""
        now_mono = time.monotonic()
        dt = now_mono - self._last_ts if self._last_ts is not None else 0.0
        self._last_ts = now_mono

        cpu = float(psutil.cpu_percent(interval=None))
        cpu_per_core = [
            float(x) for x in psutil.cpu_percent(interval=None, percpu=True)
        ]
        mem = psutil.virtual_memory()
        temp = cpu_temperature()

        du = psutil.disk_usage(self._disk_path)
        disk_io = _read_disk_io()
        read_bps, write_bps = _delta_rate(disk_io, self._last_disk_io, dt)
        self._last_disk_io = disk_io

        net_io = _read_net_io()
        recv_bps, sent_bps = _delta_rate(net_io, self._last_net_io, dt)
        self._last_net_io = net_io

        uptime = max(0, int(time.time() - psutil.boot_time()))
        top_cpu, top_mem = _top_processes(len(cpu_per_core))

        self._history_cpu.append(round(cpu, 1))
        self._history_mem.append(round(float(mem.percent), 1))
        self._history_temp.append(round(float(temp), 1) if temp is not None else None)

        return {
            "cpu": cpu,
            "cpu_per_core": cpu_per_core,
            "mem_percent": mem.percent,
            "mem_used": mem.used,
            "mem_total": mem.total,
            "temp": temp,
            "disk": {
                "percent": du.percent,
                "used": du.used,
                "total": du.total,
                "free": du.free,
                "read_bps": read_bps,
                "write_bps": write_bps,
            },
            "net": {
                "recv_bps": recv_bps,
                "sent_bps": sent_bps,
                "bytes_recv": net_io[0] if net_io is not None else None,
                "bytes_sent": net_io[1] if net_io is not None else None,
                "ip": self._get_ip(now_mono),
            },
            "system": {
                "uptime": uptime,
                "load": _system_load(),
                "top_cpu": top_cpu,
                "top_mem": top_mem,
            },
            "history": {
                "cpu": list(self._history_cpu),
                "mem": list(self._history_mem),
                "temp": list(self._history_temp),
            },
            "time": time.time(),
        }
