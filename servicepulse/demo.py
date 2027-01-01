"""Run a synthetic success/failure/recovery demo entirely on localhost."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time

from .config import Endpoint
from .dashboard import render
from .probe import check_all
from .store import Metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("report.html"))
    args = parser.parse_args()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            failed = self.path == "/dependency" and self.server.unavailable
            time.sleep(.04 if self.path == "/dependency" else .005)
            self.send_response(503 if failed else 200)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.unavailable = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        endpoints = [Endpoint("ready", base + "/ready"), Endpoint("dependency", base + "/dependency")]
        with tempfile.TemporaryDirectory() as directory, Metrics(Path(directory) / "demo.sqlite") as db:
            for unavailable in (False, True, False):
                server.unavailable = unavailable
                db.record(check_all(endpoints))
            args.output.write_text(render(db.report()), encoding="utf-8")
        print(f"Synthetic localhost demonstration saved to {args.output}")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    main()
