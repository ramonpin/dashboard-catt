"""Tests for MetricsCollector rates, sparkline history, and process handling."""

from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from dashboard import metrics


def test_collector_rates_clamping_and_history(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    disk_samples = iter(
        [
            SimpleNamespace(read_bytes=1000, write_bytes=2000),
            SimpleNamespace(read_bytes=3000, write_bytes=6000),
            SimpleNamespace(read_bytes=100, write_bytes=100),  # counter reset/decrease
        ]
    )
    net_samples = iter(
        [
            SimpleNamespace(bytes_recv=5000, bytes_sent=1000),
            SimpleNamespace(bytes_recv=9000, bytes_sent=3000),
            SimpleNamespace(bytes_recv=100, bytes_sent=100),
        ]
    )
    cpu_samples = iter([10.0, 20.0, 30.0, 40.0])

    def fake_monotonic() -> float:
        return now

    class FakeProc:
        def __init__(self, info: dict[str, Any], fail: bool = False) -> None:
            self._info = info
            self._fail = fail

        @property
        def info(self) -> dict[str, Any]:
            if self._fail:
                raise psutil.NoSuchProcess(pid=999)
            return self._info

    def fake_procs(_attrs: list[str]) -> list[FakeProc]:
        return [
            FakeProc(
                {"name": "gone", "cpu_percent": 50.0, "memory_percent": 1.0}, fail=True
            ),
            FakeProc({"name": "none-cpu", "cpu_percent": None, "memory_percent": 2.0}),
            FakeProc({"name": "python", "cpu_percent": 80.0, "memory_percent": 4.5}),
            FakeProc({"name": "chrome", "cpu_percent": 40.0, "memory_percent": 12.0}),
        ]

    monkeypatch.setattr(metrics.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(metrics, "lan_ip", lambda: "192.168.1.50")
    monkeypatch.setattr(metrics, "cpu_temperature", lambda: 52.3)
    monkeypatch.setattr(metrics.psutil, "disk_io_counters", lambda: next(disk_samples))
    monkeypatch.setattr(metrics.psutil, "net_io_counters", lambda: next(net_samples))
    monkeypatch.setattr(
        metrics.psutil,
        "disk_usage",
        lambda _p: SimpleNamespace(percent=40.0, used=400, total=1000, free=600),
    )
    monkeypatch.setattr(
        metrics.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(percent=55.5, used=550, total=1000),
    )
    monkeypatch.setattr(
        metrics.psutil,
        "cpu_percent",
        lambda interval=None, percpu=False: (
            [20.0, 40.0] if percpu else next(cpu_samples)
        ),
    )
    monkeypatch.setattr(metrics.psutil, "process_iter", fake_procs)

    collector = metrics.MetricsCollector(history_size=2)
    collector.calibrate()

    now = 102.0  # dt = 2.0 s
    sample1 = collector.collect()
    assert sample1["disk"]["read_bps"] == 1000.0
    assert sample1["disk"]["write_bps"] == 2000.0
    assert sample1["net"]["recv_bps"] == 2000.0
    assert sample1["net"]["sent_bps"] == 1000.0
    assert sample1["net"]["ip"] == "192.168.1.50"
    assert sample1["system"]["top_cpu"][0] == {
        "name": "python",
        "cpu": 40.0,
        "mem": 4.5,
    }
    assert sample1["system"]["top_mem"][0] == {
        "name": "chrome",
        "cpu": 20.0,
        "mem": 12.0,
    }

    now = 104.0
    sample2 = collector.collect()
    assert sample2["disk"]["read_bps"] == 0.0
    assert sample2["disk"]["write_bps"] == 0.0
    assert sample2["net"]["recv_bps"] == 0.0
    assert sample2["net"]["sent_bps"] == 0.0
    assert len(sample2["history"]["cpu"]) == 2
    assert len(sample2["history"]["mem"]) == 2
    assert len(sample2["history"]["temp"]) == 2


def test_collector_handles_missing_disk_io(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics, "lan_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(metrics, "cpu_temperature", lambda: None)
    monkeypatch.setattr(metrics.psutil, "disk_io_counters", lambda: None)
    monkeypatch.setattr(metrics.psutil, "net_io_counters", lambda: None)
    monkeypatch.setattr(metrics.psutil, "process_iter", lambda _a: [])

    collector = metrics.MetricsCollector(history_size=5)
    collector.calibrate()
    sample = collector.collect()

    assert sample["temp"] is None
    assert sample["disk"]["read_bps"] is None
    assert sample["disk"]["write_bps"] is None
    assert sample["net"]["recv_bps"] is None
    assert sample["net"]["bytes_recv"] is None
    assert sample["history"]["temp"] == [None]
