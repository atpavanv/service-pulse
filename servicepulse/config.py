"""Strict configuration parsing."""
from __future__ import annotations
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Endpoint:
    name: str
    url: str
    timeout: float = 3.0
    expected_min: int = 200
    expected_max: int = 299


def load_config(path: Path | str) -> list[Endpoint]:
    with Path(path).open("rb") as file:
        raw = file.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError("config exceeds 256 KiB")
    config = json.loads(raw)
    if not isinstance(config, dict) or set(config) != {"endpoints"}:
        raise ValueError("config must contain exactly an endpoints array")
    records = config["endpoints"]
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise ValueError("configure 1–100 endpoints")
    endpoints = []
    names = set()
    for record in records:
        if not isinstance(record, dict) or not {"name", "url"} <= set(record):
            raise ValueError("each endpoint requires a name and url")
        if set(record) - {"name", "url", "timeout", "expected_min", "expected_max"}:
            raise ValueError("unknown endpoint option")
        name, url = record["name"], record["url"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_. -]{0,63}", name):
            raise ValueError("endpoint names must be 1–64 safe display characters")
        if name in names:
            raise ValueError(f"duplicate endpoint name: {name}")
        names.add(name)
        if not isinstance(url, str) or len(url) > 2048 or any(ch.isspace() for ch in url):
            raise ValueError(f"invalid URL for {name}")
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError as exc:
            raise ValueError(f"invalid URL for {name}") from exc
        # Request URLs cannot contain credentials, fragments, or queries (which may leak secrets).
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.fragment or "?" in url or port == 0
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in url)):
            raise ValueError(f"invalid or unsupported URL for {name}")
        timeout = record.get("timeout", 3.0)
        lo = record.get("expected_min", 200)
        hi = record.get("expected_max", 299)
        if type(timeout) not in (float, int) or not math.isfinite(timeout) or not 0.1 <= timeout <= 30:
            raise ValueError("timeout must be 0.1–30 seconds")
        if type(lo) is not int or type(hi) is not int or not 100 <= lo <= hi <= 599:
            raise ValueError("expected status range must be within 100–599")
        endpoints.append(Endpoint(name, url, timeout, lo, hi))
    return endpoints
