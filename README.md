# ServicePulse

A dependency-free synthetic HTTP health monitor that gathers real probe observations, persists them in SQLite, computes success rate and latency percentiles, and exports an offline HTML dashboard. Useful when a small service needs basic uptime and latency visibility without an external monitoring subscription.

## Quick start

Python 3.10+ with SQLite 3.25+ is required. Run from the repository root:

```sh
# Synthetic service on loopback: automatically simulates recovery
python -m servicepulse.demo --output report.html
# Open report.html in a browser
python -m unittest discover -s tests -v
```

The demo runs three rounds against a real temporary localhost HTTP server: both checks pass, one endpoint returns 503, then it recovers. It produces an actual HTML report with observations collected during the run. No cloud credentials required; the demo data is synthetic and not a production-service benchmark.

### Monitor your own authorized endpoints

Create a JSON configuration with the format shown in `example/endpoints.json`:

```json
{
  "endpoints": [
    {"name":"ready", "url":"http://127.0.0.1:8080/ready", "timeout":2.0},
    {"name":"health", "url":"https://your-authorized-host.example/health",
     "timeout":3.0, "expected_min":200, "expected_max":299}
  ]
}
```

Replace the illustrative URLs with services running and authorized for testing:

```sh
python -m servicepulse --db metrics.sqlite run endpoints.json --rounds 5 --interval 10
python -m servicepulse --db metrics.sqlite report --hours 24
python -m servicepulse --db metrics.sqlite dashboard --hours 24 --output report.html
```

Set `--workers` between 1 and 32 (default 8) and `--retain-days` between 1 and 365 (default 30). Each run prints one JSON record per round; failures are recorded, not treated as orchestration failure. A scheduler may launch individual rounds periodically. Intervals are measured start-to-start where possible; rounds never overlap.

## Architecture

```mermaid
flowchart LR
  Config[Validated JSON config] --> Scheduler[Round scheduler]
  Scheduler --> Pool[Bounded worker pool]
  Pool --> HTTP[HTTP or HTTPS endpoints]
  Pool --> DB[(SQLite WAL history)]
  DB --> Summary[Windowed SQL analytics]
  Summary --> JSON[Machine-readable report]
  Summary --> HTML[Static dashboard]
```

Metrics use observation timestamps in epoch seconds and monotonic durations in milliseconds. HTTP checks measure time to receive response headers. Body content is neither downloaded deliberately nor stored. Success percentage is passing check count / total sample count, **not** a continuous availability estimate. P50/P95 use exact nearest-rank latency of successful samples; missing values are shown when all checks fail. State transitions are computed from adjacent observations in retained history; the first observation is not classified as an incident. Reports include at most the 100 latest transitions.

### CLI and data contracts

| Command | Output |
|---|---|
| `run CONFIG [--rounds N --interval SEC --workers N --retain-days N]` | JSON objects with check count, healthy count, and failure category |
| `report [--hours N]` | JSON endpoint aggregates and state transitions |
| `dashboard --output PATH [--hours N]` | Self-contained HTML, using the same report data |

Exit codes: 0 on successful orchestration, 1 on configuration or persistence error, 130 on interrupt. A failed service is a metric, not an exit-code failure. No network server or configuration editing API is exposed.

## Security and limitations

Provide only trusted configuration files and targets you have permission to monitor. URLs with usernames, passwords, query strings, and fragments are rejected; redirects and environment-configured proxy routes are intentionally not followed. HTTPS uses default certificate validation. Configurations, names and reports may still contain sensitive infrastructure metadata; store them privately. Do not present the CLI as a public URL-validation API.

Configured timeouts apply to socket operations, not a strict total deadline. DNS resolution and peers slowly sending headers may exceed the timeout; for untrusted or strict-deadline checks use isolated processes with a supervising hard deadline. The monitor checks HTTP status, not response schema or dependent business logic. It does not implement continuous alert delivery, physical host metrics, distributed storage, or production SLA measurement. The static report is refreshed by rerunning the export command. No external script or font is loaded, and names and errors are escaped.

## Container and CI

```sh
docker build -t servicepulse .
docker run --rm -v "$PWD/example:/config:ro" -v servicepulse-data:/data servicepulse --db /data/metrics.sqlite run /config/endpoints.json
```

The example container config uses localhost; adapt the URL for a real service reachable from the container's network. The image runs as a nonroot user; mounted directories must be writable by UID 10001. CI runs the dependency-free unit and localhost integration tests on Python 3.10–3.12.

Originally developed with AI assistance for the portfolio. Review the software and tests before use in an operational environment.
