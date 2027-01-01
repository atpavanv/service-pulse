"""Persist a sampled incident lifecycle independent of raw sample retention."""
from __future__ import annotations
from collections.abc import Iterable
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS monitor_meta (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS endpoint_state (
    name TEXT PRIMARY KEY,
    timestamp REAL NOT NULL,
    healthy INTEGER NOT NULL CHECK(healthy IN(0,1))
);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    opened_at REAL NOT NULL,
    closed_at REAL,
    first_status INTEGER,
    first_error TEXT,
    last_failure_at REAL NOT NULL,
    last_status INTEGER,
    last_error TEXT,
    failed_samples INTEGER NOT NULL DEFAULT 1,
    recovery_status INTEGER,
    CHECK(closed_at IS NULL OR closed_at >= opened_at)
);
CREATE UNIQUE INDEX IF NOT EXISTS incidents_open
  ON incidents(name) WHERE closed_at IS NULL;
CREATE INDEX IF NOT EXISTS incidents_closed ON incidents(closed_at);
"""


def initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # Existing stores predate persisted incidents. Replay retained history once
    # under a write lock so concurrent upgrades don't duplicate incident rows.
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not conn.execute("SELECT 1 FROM monitor_meta WHERE key='incidents_v1'").fetchone():
            history = conn.execute("""
                SELECT name,timestamp,healthy,status,error FROM observations
                ORDER BY timestamp,id
            """)
            for row in history:
                advance(conn, *row)
            conn.execute("INSERT INTO monitor_meta VALUES('incidents_v1','replayed')")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def advance(conn: sqlite3.Connection, name: str, timestamp: float, healthy: bool,
            status: int | None, error: str | None) -> None:
    prior = conn.execute("SELECT timestamp,healthy FROM endpoint_state WHERE name=?", (name,)).fetchone()
    # A delayed concurrent round is still stored for time-window statistics but
    # must not close or reopen an incident derived from newer checks.
    if prior is not None and timestamp < prior["timestamp"]:
        return
    if healthy:
        conn.execute("""
            UPDATE incidents SET closed_at=?,recovery_status=?
            WHERE name=? AND closed_at IS NULL
        """, (timestamp, status, name))
    elif prior is None or prior["healthy"]:
        conn.execute("""
            INSERT INTO incidents(name,opened_at,first_status,first_error,
                                  last_failure_at,last_status,last_error)
            VALUES(?,?,?,?,?,?,?)
        """, (name, timestamp, status, error, timestamp, status, error))
    else:
        conn.execute("""
            UPDATE incidents SET last_failure_at=?,last_status=?,last_error=?,
                                 failed_samples=failed_samples+1
            WHERE name=? AND closed_at IS NULL
        """, (timestamp, status, error, name))
    conn.execute("""
        INSERT INTO endpoint_state VALUES(?,?,?)
        ON CONFLICT(name) DO UPDATE SET timestamp=excluded.timestamp,healthy=excluded.healthy
    """, (name, timestamp, healthy))


def report(conn: sqlite3.Connection, start: float, now: float) -> list[dict]:
    # Include incidents beginning before the window but not yet resolved within it.
    rows = conn.execute("""
        SELECT * FROM incidents
        WHERE opened_at<=? AND (closed_at IS NULL OR closed_at>=?)
        ORDER BY (closed_at IS NULL) DESC, opened_at DESC,id DESC LIMIT 100
    """, (now, start))
    result = []
    for row in rows:
        item = dict(row)
        end = item["closed_at"]
        item["state"] = "open" if end is None or end > now else "resolved"
        if item["state"] == "open":
            item["closed_at"] = None
            item["recovery_status"] = None
        # Report is normally current; historical reports cannot reconstruct
        # intermediate failed_samples or last errors after raw history expires.
        item["elapsed_seconds"] = round(max(0, min(now, end if end is not None else now)-item["opened_at"]), 3)
        result.append(item)
    return result
