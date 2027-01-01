"""Stable CSV schemas for spreadsheet ingestion and downstream automation."""
from __future__ import annotations
import csv
import io
from typing import Any

ENDPOINT_FIELDS = (
    "name", "checks", "passing", "check_success_pct", "avg_probe_ms", "p50_ms", "p95_ms",
    "latest_healthy", "latest_status", "latest_error", "latest_timestamp",
)
INCIDENT_FIELDS = (
    "id", "name", "state", "opened_at", "closed_at", "elapsed_seconds",
    "failed_samples", "first_status", "first_error", "last_failure_at",
    "last_status", "last_error", "recovery_status",
)


def _cell(value: Any) -> Any:
    # Do not permit a string imported from an edited database to be interpreted
    # as a spreadsheet formula when a CSV is opened in a spreadsheet.
    if isinstance(value, str) and (
        value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def render_csv(rows: list[dict], fields: tuple[str, ...]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: _cell(row.get(field)) for field in fields})
    return output.getvalue()
