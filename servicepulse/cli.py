"""Collect synthetic checks, query metrics, or export a static HTML dashboard."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import time

from .config import load_config
from .dashboard import render
from .export import ENDPOINT_FIELDS, INCIDENT_FIELDS, render_csv
from .probe import check_all
from .store import Metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Execute configured HTTP checks")
    run.add_argument("config", type=Path)
    run.add_argument("--rounds", type=int, default=1)
    run.add_argument("--interval", type=float, default=10)
    run.add_argument("--workers", type=int, default=8)
    run.add_argument("--retain-days", type=int, default=30)
    run.add_argument("--hard-deadline", action="store_true", help="Kill isolated probe workers when the total deadline expires")
    run.add_argument("--fail-on-unhealthy", action="store_true", help="Exit 2 if any check during this run fails")
    for command in ("report", "incidents", "dashboard"):
        child = sub.add_parser(command)
        child.add_argument("--hours", type=int, default=24)
        if command == "dashboard":
            child.add_argument("--output", required=True, type=Path)
        else:
            child.add_argument("--format", choices=["json", "csv"], default="json")
        if command == "incidents":
            child.add_argument("--open-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            if not 1 <= args.rounds <= 10000 or not 0 <= args.interval <= 86400:
                raise ValueError("rounds must be 1–10,000; interval must be 0–86,400 seconds")
            if not 1 <= args.retain_days <= 365 or not 1 <= args.workers <= 32:
                raise ValueError("retention must be 1–365 days; workers must be 1–32")
            endpoints = load_config(args.config)
            had_failure = False
            with Metrics(args.db) as db:
                for round_no in range(args.rounds):
                    started = time.monotonic()
                    observations = check_all(endpoints, args.workers, hard_deadline=args.hard_deadline)
                    db.record(observations, retain_days=args.retain_days)
                    had_failure |= any(not observation.healthy for observation in observations)
                    print(json.dumps({
                        "round": round_no + 1, "checks": len(observations),
                        "healthy": sum(o.healthy for o in observations),
                        "failures": [{"name": o.name, "error": o.error} for o in observations if not o.healthy],
                    }), flush=True)
                    if round_no < args.rounds - 1:
                        time.sleep(max(0, args.interval - (time.monotonic() - started)))
            if args.fail_on_unhealthy and had_failure:
                return 2
        else:
            if not args.db.is_file():
                raise ValueError("metrics database does not exist; run checks first")
            with Metrics(args.db) as db:
                report = db.report(args.hours)
            if args.command == "report":
                if args.format == "json":
                    print(json.dumps(report, indent=2))
                else:
                    print(render_csv(report["endpoints"], ENDPOINT_FIELDS), end="")
            elif args.command == "incidents":
                rows = report["incidents"]
                if args.open_only:
                    rows = [row for row in rows if row["state"] == "open"]
                if args.format == "json":
                    print(json.dumps(rows, indent=2))
                else:
                    print(render_csv(rows, INCIDENT_FIELDS), end="")
            else:
                if args.output.resolve() == args.db.resolve():
                    raise ValueError("dashboard cannot overwrite database")
                args.output.write_text(render(report), encoding="utf-8")
                print(args.output)
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"servicepulse: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
