"""Stable CSV schemas for spreadsheet ingestion and downstream automation."""
from __future__ import annotations
import csv
import io
import os
from pathlib import Path
import tempfile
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


def write_private_report(path: Path, text: str, database: Path | None = None) -> None:
    """Atomically replace an HTML report without truncating the SQLite store."""
    if database is not None:
        db = database.resolve()
        protected = {db, *(Path(str(db) + suffix).resolve()
                           for suffix in ("-wal", "-shm", "-journal"))}
        if path.resolve() in protected:
            raise ValueError("report cannot overwrite database or journal files")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".report-", delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # Atomic rename (same directory); temp file is created privately.
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
