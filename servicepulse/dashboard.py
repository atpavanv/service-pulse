"""Escaped, self-contained HTML report; no external scripts or fonts."""
from __future__ import annotations
from datetime import datetime, timezone
from html import escape
from typing import Any


def _date(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _value(value: Any) -> str:
    return "—" if value is None else escape(str(value))


def render(report: dict[str, Any]) -> str:
    rows = []
    for endpoint in report["endpoints"]:
        healthy = endpoint["latest_healthy"]
        state = "Healthy" if healthy else "Failing"
        klass = "healthy" if healthy else "failing"
        pct = max(0, min(100, float(endpoint["check_success_pct"])))
        name = escape(endpoint["name"])
        rows.append(
            f'<tr><th scope="row">{name}</th><td><span class="{klass}">{state}</span></td>'
            f'<td>{endpoint["checks"]}</td><td><div class="meter" '
            f'aria-label="{pct:.2f}% checks successful"><i style="width:{pct:.2f}%"></i></div>'
            f'{pct:.2f}%</td><td>{_value(endpoint["p50_ms"])}</td>'
            f'<td>{_value(endpoint["p95_ms"])}</td>'
            f'<td>{_value(endpoint["latest_status"])}</td>'
            f'<td>{_value(endpoint["latest_error"])}</td>'
            f'<td>{_date(endpoint["latest_timestamp"])}</td></tr>'
        )
    incidents = []
    for item in report["transitions"]:
        incidents.append(
            f'<li><time>{_date(item["timestamp"])}</time> — '
            f'<strong>{escape(item["name"])}</strong>: '
            + ('recovered' if item["healthy"] else 'started failing')
            + f' ({_value(item["status"] or item["error"])})</li>'
        )
    lifecycle = []
    for item in report.get("incidents", []):
        state = "Open" if item["state"] == "open" else "Resolved"
        klass = "failing" if state == "Open" else "healthy"
        lifecycle.append(
            f'<tr><th scope="row">{escape(item["name"])}</th>'
            f'<td><span class="{klass}">{state}</span></td>'
            f'<td>{_date(item["opened_at"])}</td>'
            f'<td>{_date(item["closed_at"]) if item["closed_at"] is not None else "—"}</td>'
            f'<td>{item["elapsed_seconds"]:.1f}</td>'
            f'<td>{item["failed_samples"]}</td><td>{_value(item["last_error"])}</td></tr>'
        )
    lifecycle_rows = "".join(lifecycle) or '<tr><td colspan="7">No overlapping incidents.</td></tr>'
    generated = _date(report["generated_at"])
    endpoint_rows = "".join(rows) or '<tr><td colspan="9">No checks in this time window.</td></tr>'
    incident_list = "".join(incidents) or '<li>No recorded transitions in this time window.</li>'
    healthy_count = sum(1 for e in report["endpoints"] if e["latest_healthy"])
    checked_count = len(report["endpoints"])
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>ServicePulse — Synthetic monitor</title>
<style>
:root {{color-scheme:dark;--bg:#07121e;--panel:#101f2f;--muted:#b4c3d5;--accent:#5ee4c0}}
*{{box-sizing:border-box}}body{{margin:0;font:16px/1.5 system-ui,sans-serif;background:var(--bg);color:#edf5ff}}
main{{max-width:1140px;margin:auto;padding:44px 20px}}h1{{font-size:clamp(1.8rem,4vw,2.7rem);margin:0}}h2{{font-size:1.2rem}}
p,time{{color:var(--muted)}}.cards{{display:flex;gap:14px;flex-wrap:wrap}}.card{{padding:18px 24px;background:var(--panel);border-radius:10px;min-width:160px}}
.card b{{display:block;font-size:2rem}}section{{margin-top:30px}}.table-wrap{{overflow:auto;background:var(--panel);border-radius:10px}}
table{{width:100%;border-collapse:collapse;white-space:nowrap;text-align:left;font-size:.92rem}}
th,td{{padding:12px 14px;border-bottom:1px solid #27364a}}thead{{color:var(--muted)}}.healthy{{color:#5ee4c0}}.failing{{color:#ffae95}}
.meter{{width:80px;background:#324255;height:5px;border-radius:4px;overflow:hidden}}.meter i{{display:block;height:100%;background:var(--accent)}}
li{{padding:9px 0}}footer{{font-size:.88rem;color:var(--muted);margin-top:36px}}
</style></head><body><main>
<h1>ServicePulse</h1><p>Last generated {generated} · Window: {report["window_hours"]} hours</p>
<div class="cards"><div class="card">Observed endpoints<b>{checked_count}</b></div>
<div class="card">Latest passing<b>{healthy_count}</b></div>
<div class="card">Latest failing<b>{checked_count-healthy_count}</b></div>
<div class="card">Open incidents<b>{report.get("open_incident_count", 0)}</b></div></div>
<section><h2>Endpoint health</h2><div class="table-wrap"><table>
<thead><tr><th>Endpoint</th><th>Latest state</th><th>Checks</th><th>Success</th>
<th>P50 (ms)</th><th>P95 (ms)</th><th>HTTP</th><th>Failure</th><th>Last check</th></tr></thead>
<tbody>{endpoint_rows}</tbody></table></div></section>
<section><h2>Incident lifecycle</h2><p>Open incidents survive raw observation retention. Durations are inferred from sampled checks, not exact outage intervals.</p>
<div class="table-wrap"><table><thead><tr><th>Endpoint</th><th>State</th><th>Opened</th>
<th>Recovered</th><th>Elapsed (s)</th><th>Failed samples</th><th>Last failure</th></tr></thead>
<tbody>{lifecycle_rows}</tbody></table></div></section>
<section><h2>Recent state transitions</h2><ul>{incident_list}</ul></section>
<footer>Success reflects sampled check outcomes, not continuous availability. Latency percentiles use successful HTTP checks only. No response bodies are stored.</footer>
</main></body></html>'''
