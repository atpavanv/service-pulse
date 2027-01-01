"""Transactional metric storage with time-window summaries and incident transitions."""
from __future__ import annotations
from pathlib import Path
import sqlite3
import time
from typing import Any
from .probe import Observation


class Metrics:
    def __init__(self, database: Path | str):
        path = Path(database)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                timestamp REAL NOT NULL,
                healthy INTEGER NOT NULL CHECK(healthy IN (0,1)),
                status INTEGER,
                latency_ms REAL NOT NULL CHECK(latency_ms>=0),
                error TEXT
            );
            CREATE INDEX IF NOT EXISTS observations_time ON observations(timestamp);
            CREATE INDEX IF NOT EXISTS observations_name_time ON observations(name, timestamp, id);
        """)

    def __enter__(self) -> Metrics:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.conn.close()

    def record(self, observations: list[Observation], *, retain_days: int = 30) -> None:
        if not 1 <= retain_days <= 365:
            raise ValueError("retention must be 1–365 days")
        with self.conn:
            self.conn.executemany("""
                INSERT INTO observations(name,timestamp,healthy,status,latency_ms,error)
                VALUES(?,?,?,?,?,?)
            """, [(o.name, o.timestamp, o.healthy, o.status, o.latency_ms, o.error)
                  for o in observations])
            self.conn.execute("DELETE FROM observations WHERE timestamp < ?",
                              (time.time() - retain_days * 86400,))

    def report(self, window_hours: int = 24, *, now: float | None = None) -> dict[str, Any]:
        if not 1 <= window_hours <= 24 * 365:
            raise ValueError("window must be 1–8,760 hours")
        now = time.time() if now is None else now
        cutoff = now - window_hours * 3600
        # Exact nearest-rank percentiles for successful probes only. Window queries
        # let SQLite process rows without building Python arrays of all observations.
        rows = self.conn.execute("""
            WITH bounded AS (
              SELECT * FROM observations WHERE timestamp BETWEEN ? AND ?
            ),
            success_latency AS (
              SELECT name, latency_ms,
                     ROW_NUMBER() OVER (PARTITION BY name ORDER BY latency_ms,id) AS rank,
                     COUNT(*) OVER (PARTITION BY name) AS n
              FROM bounded WHERE healthy = 1
            ),
            percentiles AS (
              SELECT name,
                     MAX(CASE WHEN rank = (n + 1) / 2 THEN latency_ms END) AS p50_ms,
                     MAX(CASE WHEN rank = (95*n + 99) / 100 THEN latency_ms END) AS p95_ms
              FROM success_latency GROUP BY name
            ),
            recent AS (
              SELECT *, ROW_NUMBER() OVER (PARTITION BY name ORDER BY timestamp DESC,id DESC) AS rank
              FROM bounded
            ),
            totals AS (
              SELECT name, COUNT(*) AS checks, SUM(healthy) AS passing,
                     AVG(latency_ms) AS avg_probe_ms
              FROM bounded GROUP BY name
            )
            SELECT totals.name, checks, passing, ROUND(100.0*passing/checks,2) AS check_success_pct,
                   ROUND(avg_probe_ms,3) AS avg_probe_ms, p50_ms, p95_ms,
                   recent.healthy AS latest_healthy, recent.status AS latest_status,
                   recent.error AS latest_error, recent.timestamp AS latest_timestamp
            FROM totals JOIN recent ON totals.name=recent.name AND recent.rank=1
            LEFT JOIN percentiles ON totals.name=percentiles.name
            ORDER BY totals.name
        """, (cutoff, now))
        summaries = [dict(row) for row in rows]
        transitions = self.conn.execute("""
            WITH ordered AS (
                SELECT *, LAG(healthy) OVER (PARTITION BY name ORDER BY timestamp,id) AS prior
                FROM observations WHERE timestamp <= ?
            )
            SELECT name, timestamp, healthy, status, error
            FROM ordered WHERE timestamp >= ? AND prior IS NOT NULL AND prior != healthy
            ORDER BY timestamp DESC,id DESC LIMIT 100
        """, (now, cutoff))
        return {
            "generated_at": now,
            "window_hours": window_hours,
            "endpoints": summaries,
            "transitions": [dict(row) for row in transitions],
        }
