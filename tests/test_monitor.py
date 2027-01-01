from contextlib import redirect_stdout
import io
import csv
import json
from pathlib import Path
import socket
import os
import stat
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

from servicepulse.cli import main
from servicepulse.config import Endpoint, load_config
from servicepulse.dashboard import render
from servicepulse.export import render_csv, ENDPOINT_FIELDS, write_private_report
from servicepulse.probe import Observation, check, check_all, check_isolated
from servicepulse.store import Metrics


class TestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/trickle":
            try:
                # Every individual socket operation finishes quickly while the
                # full header read takes much longer than the configured deadline.
                for char in b"HTTP/1.0 200 OK\r\nX-Description: slow\r\n\r\n":
                    self.wfile.write(bytes([char]))
                    self.wfile.flush()
                    time.sleep(.03)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if self.path == "/slow":
            time.sleep(.25)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
        elif self.path == "/down":
            self.send_response(503)
        else:
            self.send_response(200)
        try:
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *_):
        pass


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_status_and_no_redirect(self):
        endpoints = [Endpoint("ok", self.url + "/ok"), Endpoint("down", self.url + "/down"),
                     Endpoint("redirect", self.url + "/redirect")]
        result = check_all(endpoints)
        self.assertEqual([o.status for o in result], [200,503,302])
        self.assertEqual([o.healthy for o in result], [True,False,False])
        self.assertEqual(result[1].error, "unexpected_status")

    def test_flexible_status(self):
        result = check(Endpoint("down", self.url + "/down", expected_min=500, expected_max=599))
        self.assertTrue(result.healthy)

    def test_timeout(self):
        result = check(Endpoint("slow", self.url + "/slow", timeout=.1))
        self.assertEqual(result.error, "timeout")
        self.assertIsNone(result.status)

    def test_hard_deadline_interrupts_drip_fed_headers(self):
        endpoint = Endpoint("trickle", self.url + "/trickle", timeout=.3)
        result = check_isolated(endpoint)
        self.assertFalse(result.healthy)
        self.assertEqual(result.error, "deadline_exceeded")
        self.assertLess(result.latency_ms, 1500)

    def test_isolated_probe_success(self):
        [result] = check_all([Endpoint("ok", self.url + "/ok", timeout=2.0)],
                             hard_deadline=True)
        self.assertTrue(result.healthy)
        self.assertEqual(result.status, 200)

    def test_connection_refused(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            result = check(Endpoint("closed", f"http://127.0.0.1:{port}", timeout=.1))
            self.assertEqual(result.error, "connection_error")

    def test_exit_code_and_report_csv(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            directory = Path(tmp)
            config = directory / "config.json"
            config.write_text(json.dumps({"endpoints": [{"name": "down", "url": self.url + "/down"}]}))
            db = directory / "metrics.sqlite"
            self.assertEqual(main(["--db", str(db), "run", str(config), "--fail-on-unhealthy"]), 2)
            out.seek(0)
            out.truncate(0)
            self.assertEqual(main(["--db", str(db), "incidents", "--open-only", "--format", "csv"]), 0)
            incidents = list(csv.DictReader(io.StringIO(out.getvalue())))
            self.assertEqual((incidents[0]["name"], incidents[0]["state"]), ("down", "open"))
            out.seek(0)
            out.truncate(0)
            self.assertEqual(main(["--db", str(db), "report", "--format", "csv"]), 0)
            metrics = list(csv.DictReader(io.StringIO(out.getvalue())))
            self.assertEqual(metrics[0]["latest_status"], "503")

    def test_cli_integration(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            directory = Path(tmp)
            config = directory / "config.json"
            config.write_text(json.dumps({"endpoints": [{"name": "ok", "url": self.url}]}))
            db = directory / "metrics.sqlite"
            output = directory / "report.html"
            self.assertEqual(main(["--db", str(db), "run", str(config), "--rounds", "2", "--interval", "0"]), 0)
            self.assertEqual(len(out.getvalue().splitlines()), 2)
            self.assertEqual(main(["--db", str(db), "dashboard", "--output", str(output)]), 0)
            self.assertIn("Latest passing", output.read_text())
            with Metrics(db) as metrics:
                self.assertEqual(metrics.report()["endpoints"][0]["checks"], 2)


class ConfigTests(unittest.TestCase):
    def parse(self, record):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(record))
            return load_config(path)

    def test_valid(self):
        self.assertEqual(self.parse({"endpoints": [{"name": "web", "url": "https://localhost:8443/health"}]})[0].timeout, 3)

    def test_bad_urls_options_and_types(self):
        base = {"name": "web", "url": "https://localhost"}
        invalid = [
            {"url": "file:///etc/passwd"}, {"url": "http://user:pass@localhost"},
            {"url": "http://localhost?secret=1"}, {"url": "http://localhost:99999"},
            {"timeout": float("inf")}, {"timeout": True}, {"expected_min": True},
            {"expected_min": 400}, {"unknown": "x"}, {"name": "invalid<script>"},
        ]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.parse({"endpoints": [{**base, **change}]})
        with self.assertRaises(ValueError):
            self.parse({"endpoints": [base, base]})


class MetricsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Metrics(Path(directory.name) / "metrics.sqlite")
        self.addCleanup(self.db.conn.close)
        self.now = time.time()

    def test_percentiles_and_transitions(self):
        n = self.now
        observations = [Observation("web", n-i, True, 200, float(i), None) for i in range(20,0,-1)]
        observations += [Observation("web", n-.9, False, 503, 400.0, "unexpected_status"),
                         Observation("web", n-.5, True, 200, 5.0, None)]
        self.db.record(observations)
        report = self.db.report(now=n)
        summary = report["endpoints"][0]
        self.assertEqual(summary["checks"], 22)
        self.assertEqual(summary["passing"], 21)
        self.assertEqual(summary["p50_ms"], 10.0)
        self.assertEqual(summary["p95_ms"], 19.0)
        self.assertEqual([i["healthy"] for i in report["transitions"]], [1,0])

    def test_only_failures_no_success_percentiles(self):
        self.db.record([Observation("x", self.now, False, None, 42, "timeout")])
        s = self.db.report(now=self.now)["endpoints"][0]
        self.assertEqual(s["check_success_pct"], 0)
        self.assertIsNone(s["p95_ms"])
        self.assertIsNone(s["p50_ms"])

    def test_retention_and_window(self):
        n = self.now
        self.db.record([Observation("pruned", n-2*86400, True, 200, 5, None),
                        Observation("outside-window", n-7200, True, 200, 5, None),
                        Observation("inside", n-5, True, 200, 5, None)], retain_days=1)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 2)
        self.assertEqual([x["name"] for x in self.db.report(1, now=n)["endpoints"]], ["inside"])

    def test_incident_lifecycle_survives_retention_and_late_samples(self):
        n = self.now
        self.db.record([Observation("web", n-2*86400, False, 503, 20, "unexpected_status")], retain_days=1)
        report = self.db.report(now=n)
        self.assertEqual(report["endpoints"], [])
        self.assertEqual(report["open_incident_count"], 1)
        self.assertEqual(report["incidents"][0]["opened_at"], n-2*86400)
        self.db.record([Observation("web", n-2, False, None, 100, "timeout")], retain_days=1)
        self.db.record([Observation("web", n-5, True, 200, 5, None)], retain_days=1)
        incident = self.db.report(now=n)["incidents"][0]
        self.assertEqual(incident["failed_samples"], 2)
        self.assertEqual(incident["state"], "open")
        self.assertEqual(incident["last_error"], "timeout")
        self.db.record([Observation("web", n-1, True, 200, 15, None)], retain_days=1)
        final = self.db.report(now=n)
        self.assertEqual(final["open_incident_count"], 0)
        self.assertEqual(final["incidents"][0]["state"], "resolved")
        self.assertEqual(final["incidents"][0]["closed_at"], n-1)
        self.assertEqual(final["incidents"][0]["recovery_status"], 200)

    def test_incident_schema_migrates_existing_samples_once(self):
        # Model a database from before incident tracking.
        path = Path(self.db.conn.execute("PRAGMA database_list").fetchone()[2])
        conn = sqlite3.connect(path)
        n = self.now
        with conn:
            conn.execute("DELETE FROM monitor_meta")
            conn.execute("INSERT INTO observations(name,timestamp,healthy,status,latency_ms,error) VALUES(?,?,?,?,?,?)",
                         ("legacy", n-1, 0, 503, 50, "unexpected_status"))
        conn.close()
        with Metrics(path) as reopened:
            self.assertEqual(reopened.report(now=n)["open_incident_count"], 1)
        with Metrics(path) as reopened:
            report = reopened.report(now=n)
            self.assertEqual(report["open_incident_count"], 1)
            self.assertEqual(report["incidents"][0]["failed_samples"], 1)

    def test_invalid_probe_timing_does_not_partially_persist(self):
        with self.assertRaises(ValueError):
            self.db.record([Observation("good", self.now, True, 200, 1, None),
                            Observation("invalid", self.now, True, 200, float("inf"), None)])
        self.assertEqual(self.db.report(now=self.now)["endpoints"], [])

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_private_db_and_atomic_report_permissions(self):
        path = Path(self.db.conn.execute("PRAGMA database_list").fetchone()[2])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        output = path.parent / "report.html"
        output.write_text("old")
        write_private_report(output, "updated", path)
        self.assertEqual(output.read_text(), "updated")
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        for target in (path, Path(str(path)+"-wal"), Path(str(path)+"-shm")):
            with self.subTest(path=target), self.assertRaises(ValueError):
                write_private_report(target, "bad", path)
        self.assertEqual(self.db.report(now=self.now)["endpoints"], [])

    def test_report_snapshot_ignores_concurrent_write(self):
        path = Path(self.db.conn.execute("PRAGMA database_list").fetchone()[2])
        n = self.now
        self.db.record([Observation("web", n-20, True, 200, 1, None)])
        with Metrics(path) as other:
            self.db.conn.execute("BEGIN")
            # Fix this reader's snapshot before the concurrent writer commits.
            self.db.conn.execute("SELECT COUNT(*) FROM observations").fetchone()
            other.record([Observation("web", n-10, False, 503, 2, "unexpected_status")])
            summary = self.db.report(now=n)
            self.assertEqual(summary["endpoints"][0]["latest_status"], 200)
            self.assertEqual(summary["open_incident_count"], 0)
            self.db.conn.rollback()
        self.assertEqual(self.db.report(now=n)["open_incident_count"], 1)

    def test_csv_formula_injection_escaped(self):
        text = render_csv([{"name": "=1+1", "latest_error": "  @bad", "checks": 1}], ENDPOINT_FIELDS)
        row = next(csv.DictReader(io.StringIO(text)))
        self.assertEqual(row["name"], "'=1+1")
        self.assertEqual(row["latest_error"], "'  @bad")
        self.assertEqual(row["checks"], "1")

    def test_dashboard_escapes_untrusted_db(self):
        self.db.record([Observation("<script>alert(1)</script>", self.now, False, None, 5, "<img>")])
        html = render(self.db.report(now=self.now))
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;img&gt;", html)
        self.assertIn("Content-Security-Policy", html)
        self.assertIn("Incident lifecycle", html)
