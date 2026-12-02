"""Internet speed test against Cloudflare's public speed endpoints (the ones speed.cloudflare.com uses)."""
from __future__ import annotations

import statistics
import threading
import time

import requests

BASE = "https://speed.cloudflare.com"
UA = {"User-Agent": "wifimon-speedtest"}


def _latency(s: requests.Session, n: int = 8) -> tuple[float, float]:
    rtts = []
    for _ in range(n):
        t0 = time.perf_counter()
        s.get(f"{BASE}/__down?bytes=0", timeout=5, headers=UA)
        rtts.append((time.perf_counter() - t0) * 1000)
    rtts.sort()
    rtts = rtts[: max(3, n - 2)]  # drop the slowest (connection setup)
    jitter = statistics.mean(abs(a - b) for a, b in zip(rtts, rtts[1:])) if len(rtts) > 1 else 0
    return round(min(rtts), 1), round(jitter, 1)


def _download(s: requests.Session, seconds: float) -> float:
    total, t0 = 0, time.perf_counter()
    size = 2_000_000
    while time.perf_counter() - t0 < seconds:
        with s.get(f"{BASE}/__down?bytes={size}", stream=True, timeout=20, headers=UA) as r:
            for chunk in r.iter_content(65536):
                total += len(chunk)
                if time.perf_counter() - t0 >= seconds:
                    break
        size = min(size * 2, 50_000_000)
    return total * 8 / (time.perf_counter() - t0) / 1e6


def _upload(s: requests.Session, seconds: float) -> float:
    total, t0 = 0, time.perf_counter()
    size = 250_000
    while time.perf_counter() - t0 < seconds:
        s.post(f"{BASE}/__up", data=b"0" * size, timeout=30, headers=UA)
        total += size
        size = min(size * 2, 8_000_000)
    return total * 8 / (time.perf_counter() - t0) / 1e6


_running = threading.Lock()


def run(seconds: float = 8) -> dict:
    """Blocking; ~20 s. Uses roughly (download speed × 8 s) of data, e.g. ~20 MB at 20 Mbps."""
    if not _running.acquire(blocking=False):
        return {"error": "a test is already running"}
    try:
        s = requests.Session()
        ping, jitter = _latency(s)
        down = _download(s, seconds)
        up = _upload(s, seconds * 0.75)
        return {"down_mbps": round(down, 2), "up_mbps": round(up, 2), "ping_ms": ping, "jitter_ms": jitter, "error": None}
    except Exception as e:
        return {"down_mbps": None, "up_mbps": None, "ping_ms": None, "jitter_ms": None,
                "error": f"{type(e).__name__}: {e}"[:200]}
    finally:
        _running.release()


def is_running() -> bool:
    return _running.locked()
