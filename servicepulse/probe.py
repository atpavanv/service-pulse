"""Concurrent HTTP checks without redirect, proxy or response-body processing."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import http.client
import json
import subprocess
import sys
import socket
import ssl
import time
from urllib.parse import urlsplit

from .config import Endpoint


@dataclass(frozen=True)
class Observation:
    name: str
    timestamp: float
    healthy: bool
    status: int | None
    latency_ms: float
    error: str | None


def check(endpoint: Endpoint) -> Observation:
    timestamp = time.time()
    started = time.monotonic()
    status = None
    error = None
    connection = None
    try:
        url = urlsplit(endpoint.url)
        port = url.port or (443 if url.scheme == "https" else 80)
        if url.scheme == "https":
            connection = http.client.HTTPSConnection(
                url.hostname, port, timeout=endpoint.timeout,
                context=ssl.create_default_context(),
            )
        else:
            connection = http.client.HTTPConnection(url.hostname, port, timeout=endpoint.timeout)
        connection.request(
            "GET", url.path or "/",
            headers={"User-Agent": "ServicePulse/0.1", "Accept": "*/*", "Connection": "close"},
        )
        with connection.getresponse() as response:
            status = response.status
        if not endpoint.expected_min <= status <= endpoint.expected_max:
            error = "unexpected_status"
    except (socket.timeout, TimeoutError):
        error = "timeout"
    except ssl.SSLError:
        error = "tls_error"
    except socket.gaierror:
        error = "dns_error"
    except (http.client.HTTPException, OSError, ValueError):
        error = "connection_error"
    finally:
        if connection is not None:
            connection.close()
    return Observation(endpoint.name, timestamp, error is None, status,
                       round((time.monotonic() - started) * 1000, 3), error)


def check_isolated(endpoint: Endpoint) -> Observation:
    """Place DNS, TLS and slow headers behind a subprocess deadline.

    Accounting includes subprocess startup on the parent; successful latency
    comes from the child HTTP check itself, not the Python startup overhead.
    """
    timestamp = time.time()
    started = time.monotonic()
    try:
        child = subprocess.run(
            [sys.executable, "-m", "servicepulse.probe_worker"],
            input=json.dumps(asdict(endpoint)), text=True, capture_output=True,
            timeout=endpoint.timeout, check=True,
        )
        result = Observation(**json.loads(child.stdout))
        if result.name != endpoint.name:
            raise ValueError("probe returned the wrong endpoint")
        return result
    except subprocess.TimeoutExpired:
        # subprocess.run terminates and reaps the worker on deadline.
        error = "deadline_exceeded"
    except (subprocess.CalledProcessError, OSError, TypeError, ValueError):
        error = "worker_error"
    return Observation(endpoint.name, timestamp, False, None,
                       round((time.monotonic() - started) * 1000, 3), error)


def check_all(endpoints: list[Endpoint], workers: int = 8, *, hard_deadline: bool = False) -> list[Observation]:
    if not 1 <= workers <= 32:
        raise ValueError("workers must be 1–32")
    if not endpoints:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(endpoints))) as pool:
        return list(pool.map(check_isolated if hard_deadline else check, endpoints))
