# dashboard-catt

Web dashboard that shows real-time machine metrics, Madrid environment data, and
RSS feed summaries across 4 auto-rotating pages. It updates over WebSockets and
can be cast full-screen to any device supported by
[`catt`](https://github.com/skorokithakis/catt) (Chromecast, Google TV, etc.).

## Requirements

- Python >= 3.14
- [uv](https://docs.astral.sh/uv/)
- [just](https://github.com/casey/just) (optional, for the shortcuts)
- A `catt`-compatible device on the same local network (only needed for casting)

## Installation

```sh
uv sync
```

## Usage

```sh
just run
# or: uv run python -m dashboard [--port 8000] [-d "Living room"] [--no-cast] [--config path/to/settings.json]
```

The program is self-contained: it starts the server (port 8000, reachable from
the network) and, once it is ready, sends the dashboard full-screen to `catt`'s
**default device** with `catt cast_site`. When the server shuts down it
disconnects the device (`catt stop`). If casting fails, it retries 5 times, 15 s
apart.

- `-d`, `--device`: device name or IP, instead of the default one.
- `--no-cast`: server only, no casting.
- `--config`: path to the JSON settings file (defaults to
  `${XDG_CONFIG_HOME:-~/.config}/dashboard-catt/settings.json`).
- Settings edited from `/admin` (refresh interval, °C/°F units, page rotation,
  visible cards) are persisted to disk and applied live over WebSocket.
- The server can be shut down cleanly from `/admin` ("Apagar servidor").
- You can list devices with `catt scan` and set the default with
  `catt set_default "Living room"`.

The machine's local IP is used so the device can reach the server, so the port
must not be blocked by the firewall. You can also open <http://localhost:8000/>
in a browser.

## Dashboard Pages

1. **Rendimiento**: CPU (with sparkline), Memory (with sparkline), CPU
   Temperature (with sparkline), and System (uptime, load average, top 3 CPU and
   memory processes).
2. **Disco y Red**: Root disk usage + live read/write throughput, and live
   network download/upload speeds + totals + local IP.
3. **Madrid y Entorno**: Extended Madrid weather (hourly +3/+6/+9/+12h and 3-day
   forecast, rain probability, UV, sunrise/sunset), European Air Quality Index +
   pollen, and Spanish PVPC hourly electricity prices with a 24h bar chart.
4. **Noticias (RSS)**: 2×2 summary of the latest 4 posts from
   `https://ramonpin.github.io/news-share/feed.xml` (refreshed every 15 min).

Pages with no enabled cards are skipped automatically; page rotation and fixed
page selection can be configured in `/admin`.

## How it works

- `GET /` serves the dashboard ([`index.html`](src/dashboard/static/index.html))
  and `GET /admin` serves the settings page
  ([`admin.html`](src/dashboard/static/admin.html)).
- `WS /ws` pushes a unified JSON snapshot from a single background sampler on
  the configured interval (`cpu`, `cpu_per_core`, `mem_*`, `temp`, `disk`,
  `net`, `system`, `history`, `weather`, `air`, `pvpc`, `rss`, `settings`).
- System metrics are collected with `psutil`. Missing sensors or I/O counters
  fall back cleanly to `n/d`.
- External data requires no API keys:
  - Weather forecast: [Open-Meteo](https://open-meteo.com/) (refreshed every 10
    min).
  - Air quality & pollen: Open-Meteo Air Quality API (every 30 min).
  - Electricity prices (PVPC): Red Eléctrica de España
    ([`apidatos.ree.es`](https://apidatos.ree.es/)) (every 30 min + midnight
    rollover).
  - RSS summary: `https://ramonpin.github.io/news-share/feed.xml` (every 15
    min).

## Development

| Recipe           | Description                     |
| ---------------- | ------------------------------- |
| `just check`     | Lint, type check, and run tests |
| `just lint`      | `ruff check`                    |
| `just typecheck` | `ty check`                      |
| `just test`      | `pytest`                        |
| `just fmt`       | Format and fix with `ruff`      |
| `just run`       | Start the server and cast       |

## Structure

```
src/dashboard/
├── __main__.py        # CLI
├── app.py             # FastAPI + WebSocket + lifecycle
├── cast.py            # Automatic casting with catt
├── config.py          # Settings models + atomic JSON persistence
├── external.py        # Open-Meteo weather/air + REE PVPC clients
├── metrics.py         # psutil collector + sparkline history
└── static/
    ├── index.html     # TV dashboard
    └── admin.html     # Settings & shutdown page
tests/
├── test_api.py
├── test_config.py
├── test_external.py
└── test_metrics.py
```
